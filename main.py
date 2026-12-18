"""SMART-UNIVERSAL-SERVIS: uy xizmatlariga buyurtma beruvchi Telegram bot."""

import asyncio
import logging
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional, Sequence, Set, Tuple

import asyncpg
from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.base import BaseStorage
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    BotCommand,
    CallbackQuery,
    ErrorEvent,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    TelegramObject,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder
from pydantic_settings import BaseSettings, SettingsConfigDict

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger("smart_servis")

# ============================================================
# SETTINGS
# ============================================================


class Settings(BaseSettings):
    BOT_TOKEN: str
    ADMIN_IDS: str

    DB_HOST: str
    DB_PORT: int
    DB_NAME: str
    DB_USER: str
    DB_PASSWORD: str

    # Ixtiyoriy: berilsa FSM holatlari Redis'da saqlanadi va bot qayta
    # ishga tushganda yo'qolmaydi (pip install redis kerak).
    REDIS_URL: Optional[str] = None

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    @property
    def admin_ids_list(self) -> List[int]:
        ids = []
        for part in self.ADMIN_IDS.split(","):
            part = part.strip()
            if part:
                ids.append(int(part))
        return ids


settings = Settings()
ADMIN_IDS = frozenset(settings.admin_ids_list)

# O'zbekistonda yozgi vaqt yo'q, shuning uchun doimiy UTC+5 yetarli.
TZ = timezone(timedelta(hours=5))
TELEGRAM_TEXT_LIMIT = 4096
PAGE_SIZE = 10
UNKNOWN = "Noma'lum"
MY_ORDERS_LIMIT = 10
ADDRESS_MIN_LEN = 5
ADDRESS_MAX_LEN = 500
NAME_MAX_LEN = 100

# ============================================================
# HELPERS
# ============================================================


class OrderStatus:
    PENDING = "pending"  # usta biriktirilmagan, admin kutilmoqda
    ASSIGNED = "assigned"  # usta biriktirildi, javob kutilmoqda
    ACCEPTED = "accepted"  # usta qabul qildi
    DONE = "done"
    CANCELLED = "cancelled"

    OPEN = (PENDING, ASSIGNED, ACCEPTED)
    # Eski versiyada usta biriktirilgan buyurtmalar ham "pending" bo'lib qolgan.
    WAITING_MASTER = (PENDING, ASSIGNED)

    LABELS = {
        PENDING: "Kutilmoqda",
        ASSIGNED: "Usta biriktirildi",
        ACCEPTED: "Usta qabul qildi",
        DONE: "Bajarildi",
        CANCELLED: "Bekor qilingan",
    }

    @classmethod
    def label(cls, status: Optional[str]) -> str:
        return cls.LABELS.get(status or "", status or "Noma'lum")


def normalize_phone(raw: Optional[str], strict: bool = True) -> Optional[str]:
    """Raqamni +998XXXXXXXXX ko'rinishiga keltiradi.

    strict=False bo'lsa, xorijiy raqamlar ham (+ va 9-15 raqam) qabul qilinadi.
    """
    if not raw:
        return None
    cleaned = re.sub(r"[\s\-()]", "", raw.strip())
    if not re.fullmatch(r"\+?\d+", cleaned):
        return None
    digits = cleaned.lstrip("+")
    if len(digits) == 9:
        return "+998" + digits
    if len(digits) == 12 and digits.startswith("998"):
        return "+" + digits
    if not strict and 9 <= len(digits) <= 15:
        return "+" + digits
    return None


def phone_tail(phone: str) -> str:
    """Raqamning oxirgi 9 ta raqami (formatdan qat'i nazar solishtirish uchun)."""
    return re.sub(r"\D", "", phone)[-9:]


def fmt_dt(dt: Optional[datetime]) -> str:
    if dt is None:
        return "-"
    if dt.tzinfo is not None:
        dt = dt.astimezone(TZ)
    return dt.strftime("%d.%m.%Y %H:%M")


def clip(text: str, limit: int = TELEGRAM_TEXT_LIMIT) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 4] + "\n..."


def parse_id(data: Optional[str], prefix: str) -> Optional[int]:
    if not data or not data.startswith(prefix):
        return None
    tail = data[len(prefix):]
    return int(tail) if tail.isdigit() else None


def location_text(address: Optional[str], lat: Any, lon: Any) -> str:
    if address:
        return address
    if lat is not None and lon is not None:
        return f"Lokatsiya: {float(lat):.6f}, {float(lon):.6f}"
    return "Manzil ko'rsatilmagan"


def to_decimal(value: Optional[float]) -> Optional[Decimal]:
    return None if value is None else Decimal(str(value))


# ============================================================
# DATABASE
# ============================================================


class Database:
    def __init__(self):
        self.pool: Optional[asyncpg.Pool] = None

    async def connect(self):
        self.pool = await asyncpg.create_pool(
            host=settings.DB_HOST,
            port=settings.DB_PORT,
            database=settings.DB_NAME,
            user=settings.DB_USER,
            password=settings.DB_PASSWORD,
            min_size=1,
            max_size=10,
        )
        logger.info("Database connected")

    async def disconnect(self):
        if self.pool:
            await self.pool.close()
            logger.info("Database disconnected")

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[asyncpg.Connection]:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                yield conn

    async def execute(self, query: str, *args):
        async with self.pool.acquire() as conn:
            return await conn.execute(query, *args)

    async def fetch(self, query: str, *args):
        async with self.pool.acquire() as conn:
            return await conn.fetch(query, *args)

    async def fetchrow(self, query: str, *args):
        async with self.pool.acquire() as conn:
            return await conn.fetchrow(query, *args)

    async def fetchval(self, query: str, *args):
        async with self.pool.acquire() as conn:
            return await conn.fetchval(query, *args)


db = Database()

# ============================================================
# MODELS
# ============================================================


@dataclass
class User:
    telegram_id: int
    username: Optional[str] = None
    first_name: Optional[str] = None
    phone_number: Optional[str] = None
    id: Optional[int] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


@dataclass
class Service:
    id: int
    name: str
    created_at: Optional[datetime] = None


@dataclass
class ServiceType:
    id: int
    service_id: int
    name: str
    created_at: Optional[datetime] = None


@dataclass
class Master:
    id: int
    first_name: str
    last_name: str
    phone_number: str
    telegram_username: Optional[str] = None
    telegram_id: Optional[int] = None
    is_active: bool = True
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    service_ids: List[int] = field(default_factory=list)
    service_names: List[str] = field(default_factory=list)

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"


@dataclass
class Order:
    user_id: int
    service_id: int
    service_type_id: int
    user_phone: str
    location_latitude: Optional[Decimal] = None
    location_longitude: Optional[Decimal] = None
    location_address: Optional[str] = None
    master_id: Optional[int] = None
    status: str = OrderStatus.PENDING
    notes: Optional[str] = None
    id: Optional[int] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


# ============================================================
# STATES
# ============================================================


class OrderStates(StatesGroup):
    choosing_service = State()
    choosing_service_type = State()
    waiting_location = State()
    waiting_phone = State()
    confirming_order = State()


class AdminStates(StatesGroup):
    waiting_master_first_name = State()
    waiting_master_last_name = State()
    waiting_master_username = State()
    waiting_master_phone = State()
    waiting_master_services = State()


class MasterLinkStates(StatesGroup):
    waiting_contact = State()


# ============================================================
# MESSAGES
# ============================================================


class Messages:
    # --- Tugmalar (filtrlarda ham shu konstantalar ishlatiladi) ---
    BTN_ORDER = "Buyurtma berish"
    BTN_MY_ORDERS = "Mening buyurtmalarim"
    BTN_BACK = "Orqaga"
    BTN_CANCEL = "Bekor qilish"
    BTN_MAIN_MENU = "Bosh menyu"
    BTN_SEND_PHONE = "Raqam yuborish"
    BTN_SEND_LOCATION = "Lokatsiya yuborish"
    BTN_SKIP = "O'tkazib yuborish"
    BTN_CONFIRM = "Tasdiqlash"

    BTN_ADD_MASTER = "Usta qo'shish"
    BTN_DELETE_MASTER = "Usta o'chirish"
    BTN_RESTORE_MASTER = "Ustani tiklash"
    BTN_LIST_MASTERS = "Ustalar ro'yxati"
    BTN_LIST_ORDERS = "Buyurtmalar"
    BTN_BACK_TO_ADMIN = "Admin paneliga qaytish"

    BTN_ACCEPT = "Qabul qilish"
    BTN_REJECT = "Rad etish"
    BTN_DONE = "Bajarildi"

    # --- Foydalanuvchi ---
    WELCOME = (
        "Assalomu alaykum!\n\n"
        "Uy xizmatlariga buyurtma berish botiga xush kelibsiz.\n\n"
        f"Buyurtma berish uchun \"{BTN_ORDER}\" tugmasini bosing."
    )
    MAIN_MENU = "Bosh menyu"
    SELECT_SERVICE = "Quyidagi xizmatlardan birini tanlang:"
    SELECT_SERVICE_TYPE = "Qaysi turdagi ishni bajarishingiz kerak?"
    NO_SERVICES = "Hozircha xizmatlar mavjud emas. Keyinroq urinib ko'ring."
    NO_SERVICE_TYPES = "Bu xizmat uchun ish turlari hali qo'shilmagan."
    SERVICE_CHOSEN = "Tanlandi: {service} - {service_type}"

    SEND_LOCATION = (
        "Iltimos, manzilni yuboring.\n\n"
        f"Pastdagi \"{BTN_SEND_LOCATION}\" tugmasini bosing yoki manzilni matn "
        "ko'rinishida yozing."
    )
    ADDRESS_TOO_SHORT = "Manzil juda qisqa. Iltimos, to'liqroq yozing."
    ADDRESS_TOO_LONG = f"Manzil juda uzun ({ADDRESS_MAX_LEN} belgidan oshmasin)."
    LOCATION_EXPECTED = "Iltimos, lokatsiya yuboring yoki manzilni matn ko'rinishida yozing."

    SEND_PHONE = (
        "Iltimos, telefon raqamingizni yuboring.\n\n"
        f"Pastdagi \"{BTN_SEND_PHONE}\" tugmasini bosing yoki raqamni "
        "+998XXXXXXXXX ko'rinishida yozing."
    )
    NOT_OWN_CONTACT = (
        "Iltimos, o'zingizning kontaktingizni yuboring yoki raqamni matn "
        "ko'rinishida yozing."
    )

    CONFIRM_ORDER = (
        "Buyurtmangizni tasdiqlang:\n\n"
        "Xizmat: {service}\n"
        "Ish turi: {service_type}\n"
        "Manzil: {location}\n"
        "Telefon: {phone}\n\n"
        "Buyurtmani tasdiqlaysizmi?"
    )
    ORDER_IN_PROGRESS = "Buyurtma yuborilmoqda..."
    ORDER_SESSION_EXPIRED = "Buyurtma ma'lumotlari topilmadi. Iltimos, qaytadan boshlang."
    ORDER_CANCELLED_BY_USER = "Buyurtma bekor qilindi"

    ORDER_SUCCESS = (
        "Buyurtma #{order_id} qabul qilindi!\n\n"
        "Sizga usta biriktirildi:\n"
        "Ism: {master_name}\n"
        "Telefon: {master_phone}\n"
        "{username_line}"
        "\nUsta tez orada siz bilan bog'lanadi."
    )
    ORDER_NO_MASTER = (
        "Buyurtma #{order_id} qabul qilindi!\n\n"
        "Afsuski, hozirda bu xizmat uchun bo'sh usta yo'q.\n"
        "Adminlar tez orada siz bilan bog'lanadi."
    )

    NO_MY_ORDERS = "Sizda hali buyurtmalar yo'q"
    MY_ORDERS_HEADER = f"Sizning buyurtmalaringiz (oxirgi {MY_ORDERS_LIMIT} ta):\n\n"
    CANCEL_ORDER_ASK = "Buyurtma #{order_id} ni bekor qilmoqchimisiz?"
    CANCEL_ORDER_DONE = "Buyurtma #{order_id} bekor qilindi."
    CANCEL_ORDER_FAILED = "Bu buyurtmani endi bekor qilib bo'lmaydi."

    # --- Mijozga holat xabarlari ---
    CLIENT_ACCEPTED = (
        "Buyurtma #{order_id}: usta {master_name} buyurtmangizni qabul qildi.\n"
        "Telefon: {master_phone}"
    )
    CLIENT_REASSIGNED = (
        "Buyurtma #{order_id}: sizga boshqa usta biriktirildi.\n"
        "Ism: {master_name}\n"
        "Telefon: {master_phone}"
    )
    CLIENT_NO_MASTER = (
        "Buyurtma #{order_id}: hozircha bo'sh usta topilmadi. "
        "Adminlar tez orada siz bilan bog'lanadi."
    )
    CLIENT_DONE = (
        "Buyurtma #{order_id} bajarildi. "
        "Xizmatimizdan foydalanganingiz uchun rahmat!"
    )

    # --- Usta ---
    MASTER_LINK_ASK = (
        "Usta sifatida ro'yxatdan o'tish uchun telefon raqamingizni yuboring.\n"
        "Raqam admin kiritgan raqam bilan bir xil bo'lishi kerak."
    )
    MASTER_ALREADY_LINKED = "Siz usta sifatida ro'yxatdasiz: {name}"
    MASTER_LINKED = (
        "Siz usta sifatida bog'landingiz: {name}\n"
        "Endi yangi buyurtmalar shu yerga keladi."
    )
    MASTER_LINK_NOT_FOUND = (
        "Bu raqam faol ustalar ro'yxatida topilmadi yoki boshqa akkauntga "
        "bog'langan. Admin bilan bog'laning."
    )
    MASTER_NOT_ACTIVE = "Siz faol usta emassiz."
    MASTER_ORDER_UNAVAILABLE = "Buyurtma holati o'zgargan yoki u sizga tegishli emas."
    MASTER_REJECTED = "Siz buyurtma #{order_id} ni rad etdingiz."
    MASTER_NEW_ORDER = (
        "Yangi buyurtma #{order_id}\n\n"
        "Mijoz: {client_name}\n"
        "Telefon: {client_phone}\n"
        "Xizmat: {service}\n"
        "Ish turi: {service_type}\n"
        "Manzil: {location}\n\n"
        "Vaqt: {time}"
    )
    MASTER_ORDER_CANCELLED = "Buyurtma #{order_id} mijoz tomonidan bekor qilindi."

    # --- Admin ---
    ADMIN_PANEL = "Admin panel\n\nQuyidagi amallardan birini tanlang:"
    NO_ADMIN_RIGHTS = "Sizda admin huquqi yo'q!"
    MASTER_ADD_FIRST_NAME = "Ustaning ismini kiriting:"
    MASTER_ADD_LAST_NAME = "Ustaning familiyasini kiriting:"
    MASTER_ADD_USERNAME = (
        "Ustaning Telegram username'ini kiriting (@ belgisisiz) "
        f"yoki \"{BTN_SKIP}\" tugmasini bosing:"
    )
    MASTER_ADD_PHONE = "Ustaning telefon raqamini kiriting (+998XXXXXXXXX):"
    MASTER_ADD_SERVICES = "Usta qaysi xizmatlarni ko'rsatadi? Belgilab, \"Davom etish\" ni bosing:"
    MASTER_ADDED = (
        "Usta muvaffaqiyatli qo'shildi!\n\n"
        "{name}\n{phone}\n\n"
        "Buyurtmalar Telegram orqali kelishi uchun usta botga /usta buyrug'ini "
        "yuborib, raqamini tasdiqlashi kerak"
        "{username_hint}."
    )
    MASTER_PHONE_EXISTS = "Bu raqam bilan faol usta allaqachon mavjud."
    INVALID_USERNAME = "Username noto'g'ri (5-32 ta lotin harfi, raqam yoki _)."
    INVALID_NAME = f"Iltimos, 1-{NAME_MAX_LEN} belgidan iborat matn kiriting."
    TEXT_EXPECTED = "Iltimos, matn kiriting."
    NO_SERVICE_SELECTED = "Kamida bitta xizmatni tanlang"

    SELECT_MASTER_TO_DELETE = "O'chirish uchun ustani tanlang:"
    SELECT_MASTER_TO_RESTORE = "Tiklash uchun ustani tanlang:"
    CONFIRM_DELETE_MASTER = "{name} ni o'chirasizmi?{open_orders}"
    MASTER_DELETED = "Usta o'chirildi: {name}"
    MASTER_RESTORED = "Usta tiklandi: {name}"
    MASTER_NOT_FOUND = "Usta topilmadi"
    NO_MASTERS = "Hozircha ustalar yo'q"
    NO_INACTIVE_MASTERS = "O'chirilgan ustalar yo'q"
    MASTERS_LIST = "Ustalar ({page}/{pages}):\n\n"
    ORDERS_LIST = "Buyurtmalar ({page}/{pages}):\n\n"
    NO_ORDERS = "Hozircha buyurtmalar yo'q"

    ADMIN_NEW_ORDER = "Yangi buyurtma!\n\n{details}\n\nUstaga xabar: {notify_status}"
    ADMIN_MASTER_REJECTED = (
        "Usta {master_name} buyurtma #{order_id} ni rad etdi.\n"
        "Yangi usta: {new_master}"
    )
    ADMIN_ORDER_CANCELLED = "Buyurtma #{order_id} mijoz tomonidan bekor qilindi."
    ADMIN_MASTER_LINKED = "Usta {name} Telegram akkauntini bog'ladi."

    # --- Umumiy ---
    ERROR_GENERAL = "Xatolik yuz berdi. Iltimos, qaytadan urinib ko'ring."
    ERROR_INVALID_PHONE = (
        "Noto'g'ri telefon raqam formati. Iltimos, +998XXXXXXXXX ko'rinishida kiriting."
    )
    USE_BUTTONS = f"Iltimos, ko'rsatilgan tugmalardan foydalaning yoki \"{BTN_CANCEL}\" ni bosing."
    UNKNOWN_INPUT = "Iltimos, menyudan tanlang."
    STALE_BUTTON = "Bu tugma eskirgan. /start ni bosing."


messages = Messages()

# ============================================================
# KEYBOARDS
# ============================================================


class Keyboards:
    @staticmethod
    def main_menu() -> ReplyKeyboardMarkup:
        builder = ReplyKeyboardBuilder()
        builder.button(text=messages.BTN_ORDER)
        builder.button(text=messages.BTN_MY_ORDERS)
        builder.adjust(1)
        return builder.as_markup(resize_keyboard=True)

    @staticmethod
    def phone_request(saved_phone: Optional[str] = None) -> ReplyKeyboardMarkup:
        builder = ReplyKeyboardBuilder()
        builder.add(KeyboardButton(text=messages.BTN_SEND_PHONE, request_contact=True))
        if saved_phone:
            builder.button(text=saved_phone)
        builder.button(text=messages.BTN_BACK)
        builder.button(text=messages.BTN_CANCEL)
        builder.adjust(1)
        return builder.as_markup(resize_keyboard=True)

    @staticmethod
    def location_request() -> ReplyKeyboardMarkup:
        builder = ReplyKeyboardBuilder()
        builder.add(KeyboardButton(text=messages.BTN_SEND_LOCATION, request_location=True))
        builder.button(text=messages.BTN_BACK)
        builder.button(text=messages.BTN_CANCEL)
        builder.adjust(1)
        return builder.as_markup(resize_keyboard=True)

    @staticmethod
    def contact_request() -> ReplyKeyboardMarkup:
        builder = ReplyKeyboardBuilder()
        builder.add(KeyboardButton(text=messages.BTN_SEND_PHONE, request_contact=True))
        builder.button(text=messages.BTN_CANCEL)
        builder.adjust(1)
        return builder.as_markup(resize_keyboard=True)

    @staticmethod
    def cancel() -> ReplyKeyboardMarkup:
        builder = ReplyKeyboardBuilder()
        builder.button(text=messages.BTN_CANCEL)
        return builder.as_markup(resize_keyboard=True)

    @staticmethod
    def skip_or_cancel() -> ReplyKeyboardMarkup:
        builder = ReplyKeyboardBuilder()
        builder.button(text=messages.BTN_SKIP)
        builder.button(text=messages.BTN_CANCEL)
        builder.adjust(1)
        return builder.as_markup(resize_keyboard=True)

    @staticmethod
    def services(services: Sequence[Service]) -> InlineKeyboardMarkup:
        builder = InlineKeyboardBuilder()
        for service in services:
            builder.button(text=service.name, callback_data=f"service_{service.id}")
        builder.adjust(2)
        return builder.as_markup()

    @staticmethod
    def service_types(service_types: Sequence[ServiceType]) -> InlineKeyboardMarkup:
        builder = InlineKeyboardBuilder()
        for service_type in service_types:
            builder.button(text=service_type.name, callback_data=f"type_{service_type.id}")
        builder.button(text=messages.BTN_BACK, callback_data="back_to_services")
        builder.adjust(2)
        return builder.as_markup()

    @staticmethod
    def confirm_order() -> InlineKeyboardMarkup:
        builder = InlineKeyboardBuilder()
        builder.button(text=messages.BTN_CONFIRM, callback_data="confirm_yes")
        builder.button(text=messages.BTN_CANCEL, callback_data="confirm_no")
        builder.adjust(2)
        return builder.as_markup()

    @staticmethod
    def my_orders(cancellable_ids: Sequence[int]) -> Optional[InlineKeyboardMarkup]:
        if not cancellable_ids:
            return None
        builder = InlineKeyboardBuilder()
        for order_id in cancellable_ids:
            builder.button(text=f"#{order_id} ni bekor qilish", callback_data=f"uc_ask_{order_id}")
        builder.adjust(1)
        return builder.as_markup()

    @staticmethod
    def confirm_user_cancel(order_id: int) -> InlineKeyboardMarkup:
        builder = InlineKeyboardBuilder()
        builder.button(text="Ha, bekor qilish", callback_data=f"uc_yes_{order_id}")
        builder.button(text="Yo'q", callback_data="uc_no")
        builder.adjust(2)
        return builder.as_markup()

    @staticmethod
    def master_order_actions(order_id: int, status: str) -> Optional[InlineKeyboardMarkup]:
        builder = InlineKeyboardBuilder()
        if status in OrderStatus.WAITING_MASTER:
            builder.button(text=messages.BTN_ACCEPT, callback_data=f"mo_accept_{order_id}")
            builder.button(text=messages.BTN_REJECT, callback_data=f"mo_reject_{order_id}")
        elif status == OrderStatus.ACCEPTED:
            builder.button(text=messages.BTN_DONE, callback_data=f"mo_done_{order_id}")
        else:
            return None
        builder.adjust(2)
        return builder.as_markup()

    @staticmethod
    def admin_panel() -> InlineKeyboardMarkup:
        builder = InlineKeyboardBuilder()
        builder.button(text=messages.BTN_ADD_MASTER, callback_data="admin_add_master")
        builder.button(text=messages.BTN_DELETE_MASTER, callback_data="admin_delete_master")
        builder.button(text=messages.BTN_RESTORE_MASTER, callback_data="admin_restore_master")
        builder.button(text=messages.BTN_LIST_MASTERS, callback_data="masters_page_0")
        builder.button(text=messages.BTN_LIST_ORDERS, callback_data="orders_page_0")
        builder.adjust(2)
        return builder.as_markup()

    @staticmethod
    def services_selection(
        services: Sequence[Service], selected: Sequence[int]
    ) -> InlineKeyboardMarkup:
        builder = InlineKeyboardBuilder()
        for service in services:
            mark = "[x]" if service.id in selected else "[ ]"
            builder.button(text=f"{mark} {service.name}", callback_data=f"ms_toggle_{service.id}")
        builder.button(text="Davom etish", callback_data="ms_done")
        builder.adjust(2)
        return builder.as_markup()

    @staticmethod
    def masters_list(masters: Sequence[Master], prefix: str) -> InlineKeyboardMarkup:
        builder = InlineKeyboardBuilder()
        for master in masters:
            builder.button(
                text=f"{master.full_name} - {master.phone_number}",
                callback_data=f"{prefix}{master.id}",
            )
        builder.button(text=messages.BTN_BACK, callback_data="back_to_admin")
        builder.adjust(1)
        return builder.as_markup()

    @staticmethod
    def confirm_delete_master(master_id: int) -> InlineKeyboardMarkup:
        builder = InlineKeyboardBuilder()
        builder.button(text="Ha, o'chirish", callback_data=f"del_yes_{master_id}")
        builder.button(text="Yo'q", callback_data="back_to_admin")
        builder.adjust(2)
        return builder.as_markup()

    @staticmethod
    def pager(prefix: str, page: int, pages: int) -> InlineKeyboardMarkup:
        builder = InlineKeyboardBuilder()
        nav = 0
        if page > 0:
            builder.button(text="<<", callback_data=f"{prefix}{page - 1}")
            nav += 1
        if page < pages - 1:
            builder.button(text=">>", callback_data=f"{prefix}{page + 1}")
            nav += 1
        builder.button(text=messages.BTN_BACK_TO_ADMIN, callback_data="back_to_admin")
        builder.adjust(*([nav, 1] if nav else [1]))
        return builder.as_markup()

    @staticmethod
    def back_to_admin() -> InlineKeyboardMarkup:
        builder = InlineKeyboardBuilder()
        builder.button(text=messages.BTN_BACK_TO_ADMIN, callback_data="back_to_admin")
        return builder.as_markup()


keyboards = Keyboards()

# ============================================================
# REPOSITORIES
# ============================================================


def _row_to_user(row) -> User:
    return User(
        id=row["id"],
        telegram_id=row["telegram_id"],
        username=row["username"],
        first_name=row["first_name"],
        phone_number=row["phone_number"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class UserRepository:
    async def get_or_create(
        self,
        telegram_id: int,
        username: Optional[str] = None,
        first_name: Optional[str] = None,
    ) -> User:
        # Upsert: poyga holatida ham ikkinchi INSERT xato bermaydi, ism/username yangilanadi.
        row = await db.fetchrow(
            """
            INSERT INTO users (telegram_id, username, first_name)
            VALUES ($1, $2, $3)
            ON CONFLICT (telegram_id) DO UPDATE
                SET username = EXCLUDED.username,
                    first_name = EXCLUDED.first_name
            RETURNING *
            """,
            telegram_id,
            username,
            first_name,
        )
        return _row_to_user(row)

    async def get_by_telegram_id(self, telegram_id: int) -> Optional[User]:
        row = await db.fetchrow("SELECT * FROM users WHERE telegram_id = $1", telegram_id)
        return _row_to_user(row) if row else None

    async def update_phone(self, telegram_id: int, phone_number: str):
        await db.execute(
            "UPDATE users SET phone_number = $1 WHERE telegram_id = $2",
            phone_number,
            telegram_id,
        )


user_repo = UserRepository()


class ServiceRepository:
    async def get_all_services(self) -> List[Service]:
        rows = await db.fetch("SELECT * FROM services ORDER BY id")
        return [Service(id=r["id"], name=r["name"], created_at=r["created_at"]) for r in rows]

    async def get_service_by_id(self, service_id: Optional[int]) -> Optional[Service]:
        if service_id is None:
            return None
        row = await db.fetchrow("SELECT * FROM services WHERE id = $1", service_id)
        if not row:
            return None
        return Service(id=row["id"], name=row["name"], created_at=row["created_at"])

    async def get_service_types(self, service_id: int) -> List[ServiceType]:
        rows = await db.fetch(
            "SELECT * FROM service_types WHERE service_id = $1 ORDER BY id",
            service_id,
        )
        return [
            ServiceType(
                id=r["id"], service_id=r["service_id"], name=r["name"], created_at=r["created_at"]
            )
            for r in rows
        ]

    async def get_service_type_by_id(self, service_type_id: Optional[int]) -> Optional[ServiceType]:
        if service_type_id is None:
            return None
        row = await db.fetchrow("SELECT * FROM service_types WHERE id = $1", service_type_id)
        if not row:
            return None
        return ServiceType(
            id=row["id"],
            service_id=row["service_id"],
            name=row["name"],
            created_at=row["created_at"],
        )


service_repo = ServiceRepository()


MASTER_SELECT = """
    SELECT m.*,
           COALESCE(array_agg(s.id ORDER BY s.id) FILTER (WHERE s.id IS NOT NULL), '{}') AS service_ids,
           COALESCE(array_agg(s.name ORDER BY s.id) FILTER (WHERE s.id IS NOT NULL), '{}') AS service_names
    FROM masters m
    LEFT JOIN master_services ms ON ms.master_id = m.id
    LEFT JOIN services s ON s.id = ms.service_id
"""


def _row_to_master(row) -> Master:
    return Master(
        id=row["id"],
        first_name=row["first_name"],
        last_name=row["last_name"],
        phone_number=row["phone_number"],
        telegram_username=row["telegram_username"],
        telegram_id=row["telegram_id"],
        is_active=row["is_active"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        service_ids=list(row.get("service_ids") or []),
        service_names=list(row.get("service_names") or []),
    )


class MasterRepository:
    async def create(
        self,
        first_name: str,
        last_name: str,
        phone_number: str,
        telegram_username: Optional[str],
        service_ids: Sequence[int],
    ) -> Master:
        # Usta va uning xizmatlari bitta tranzaksiyada yoziladi: xato bo'lsa chala usta qolmaydi.
        async with db.transaction() as conn:
            row = await conn.fetchrow(
                """
                INSERT INTO masters (first_name, last_name, phone_number, telegram_username)
                VALUES ($1, $2, $3, $4)
                RETURNING *
                """,
                first_name,
                last_name,
                phone_number,
                telegram_username,
            )
            await conn.executemany(
                """
                INSERT INTO master_services (master_id, service_id) VALUES ($1, $2)
                ON CONFLICT (master_id, service_id) DO NOTHING
                """,
                [(row["id"], sid) for sid in sorted(set(service_ids))],
            )
        return _row_to_master(row)

    async def get_by_id(self, master_id: int) -> Optional[Master]:
        row = await db.fetchrow(MASTER_SELECT + " WHERE m.id = $1 GROUP BY m.id", master_id)
        return _row_to_master(row) if row else None

    async def get_by_telegram_id(self, telegram_id: int) -> Optional[Master]:
        row = await db.fetchrow(
            MASTER_SELECT + " WHERE m.telegram_id = $1 GROUP BY m.id", telegram_id
        )
        return _row_to_master(row) if row else None

    async def get_list(
        self, active: Optional[bool] = None, limit: int = 100, offset: int = 0
    ) -> List[Master]:
        rows = await db.fetch(
            MASTER_SELECT
            + """
            WHERE ($1::boolean IS NULL OR m.is_active = $1)
            GROUP BY m.id
            ORDER BY m.is_active DESC, m.id
            LIMIT $2 OFFSET $3
            """,
            active,
            limit,
            offset,
        )
        return [_row_to_master(r) for r in rows]

    async def count(self, active: Optional[bool] = None) -> int:
        return await db.fetchval(
            "SELECT COUNT(*) FROM masters WHERE ($1::boolean IS NULL OR is_active = $1)",
            active,
        )

    async def set_active(self, master_id: int, active: bool) -> bool:
        result = await db.execute(
            "UPDATE masters SET is_active = $1 WHERE id = $2 AND is_active <> $1",
            active,
            master_id,
        )
        return result.endswith(" 1")

    async def active_phone_exists(self, phone: str) -> bool:
        return await db.fetchval(
            r"""
            SELECT EXISTS (
                SELECT 1 FROM masters
                WHERE is_active AND right(regexp_replace(phone_number, '\D', '', 'g'), 9) = $1
            )
            """,
            phone_tail(phone),
        )

    async def open_orders_count(self, master_id: int) -> int:
        return await db.fetchval(
            "SELECT COUNT(*) FROM orders WHERE master_id = $1 AND status = ANY($2::text[])",
            master_id,
            list(OrderStatus.OPEN),
        )

    async def pick_for_service(
        self, service_id: int, order_id: Optional[int] = None, conn=None
    ) -> Optional[Master]:
        """Xizmat uchun eng kam band bo'lgan faol ustani tanlaydi.

        Telegram'i bog'langan (xabar yetkazsa bo'ladigan) ustalar birinchi,
        keyin ochiq buyurtmalari eng kam bo'lganlar. Shu buyurtmani avval rad
        etgan ustalar chiqarib tashlanadi.
        """
        executor = conn or db
        row = await executor.fetchrow(
            """
            SELECT m.* FROM masters m
            JOIN master_services ms ON ms.master_id = m.id
            WHERE ms.service_id = $1
              AND m.is_active
              AND NOT EXISTS (
                  SELECT 1 FROM order_rejections r
                  WHERE r.order_id = $2::bigint AND r.master_id = m.id
              )
            ORDER BY (m.telegram_id IS NULL),
                     (SELECT COUNT(*) FROM orders o
                      WHERE o.master_id = m.id AND o.status = ANY($3::text[])),
                     random()
            LIMIT 1
            """,
            service_id,
            order_id,
            list(OrderStatus.OPEN),
        )
        return _row_to_master(row) if row else None

    async def link_by_username(self, telegram_id: int, username: str) -> Optional[Master]:
        return await self._link(
            telegram_id, "lower(telegram_username) = lower($2)", username
        )

    async def link_by_phone(self, telegram_id: int, phone: str) -> Optional[Master]:
        return await self._link(
            telegram_id,
            r"right(regexp_replace(phone_number, '\D', '', 'g'), 9) = $2",
            phone_tail(phone),
        )

    async def _link(self, telegram_id: int, condition: str, value: str) -> Optional[Master]:
        try:
            row = await db.fetchrow(
                f"""
                UPDATE masters SET telegram_id = $1
                WHERE id = (
                    SELECT id FROM masters
                    WHERE telegram_id IS NULL AND is_active AND {condition}
                    ORDER BY id LIMIT 1
                )
                AND NOT EXISTS (SELECT 1 FROM masters WHERE telegram_id = $1)
                RETURNING *
                """,
                telegram_id,
                value,
            )
        except asyncpg.UniqueViolationError:
            return None
        return _row_to_master(row) if row else None


master_repo = MasterRepository()


ORDER_DETAILS_SELECT = """
    SELECT o.*,
           s.name AS service_name,
           st.name AS service_type_name,
           m.first_name AS master_first_name,
           m.last_name AS master_last_name,
           m.phone_number AS master_phone,
           m.telegram_username AS master_username,
           m.telegram_id AS master_telegram_id,
           u.first_name AS client_first_name,
           u.username AS client_username
    FROM orders o
    LEFT JOIN services s ON s.id = o.service_id
    LEFT JOIN service_types st ON st.id = o.service_type_id
    LEFT JOIN masters m ON m.id = o.master_id
    LEFT JOIN users u ON u.telegram_id = o.user_id
"""


def _row_to_order(row) -> Order:
    return Order(
        id=row["id"],
        user_id=row["user_id"],
        service_id=row["service_id"],
        service_type_id=row["service_type_id"],
        user_phone=row["user_phone"],
        location_latitude=row["location_latitude"],
        location_longitude=row["location_longitude"],
        location_address=row["location_address"],
        master_id=row["master_id"],
        status=row["status"],
        notes=row["notes"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class OrderRepository:
    async def get_details(self, order_id: int):
        return await db.fetchrow(ORDER_DETAILS_SELECT + " WHERE o.id = $1", order_id)

    async def list_details(self, limit: int, offset: int = 0):
        return await db.fetch(
            ORDER_DETAILS_SELECT + " ORDER BY o.created_at DESC, o.id DESC LIMIT $1 OFFSET $2",
            limit,
            offset,
        )

    async def list_details_by_user(self, user_id: int, limit: int):
        return await db.fetch(
            ORDER_DETAILS_SELECT
            + " WHERE o.user_id = $1 ORDER BY o.created_at DESC, o.id DESC LIMIT $2",
            user_id,
            limit,
        )

    async def count(self) -> int:
        return await db.fetchval("SELECT COUNT(*) FROM orders")

    async def transition(
        self,
        order_id: int,
        new_status: str,
        from_statuses: Sequence[str],
        *,
        master_id: Optional[int] = None,
        user_id: Optional[int] = None,
    ) -> Optional[Order]:
        """Holatni atomar o'zgartiradi: faqat kutilgan holatda va egasi to'g'ri bo'lsa."""
        query = "UPDATE orders SET status = $1 WHERE id = $2 AND status = ANY($3::text[])"
        args: List[Any] = [new_status, order_id, list(from_statuses)]
        if master_id is not None:
            args.append(master_id)
            query += f" AND master_id = ${len(args)}"
        if user_id is not None:
            args.append(user_id)
            query += f" AND user_id = ${len(args)}"
        row = await db.fetchrow(query + " RETURNING *", *args)
        return _row_to_order(row) if row else None


order_repo = OrderRepository()

# ============================================================
# ORDER FORMATTING
# ============================================================


def _master_name(row) -> Optional[str]:
    if row["master_id"] is None or row["master_first_name"] is None:
        return None
    return f"{row['master_first_name']} {row['master_last_name']}"


def _order_location(row) -> str:
    return location_text(
        row["location_address"], row["location_latitude"], row["location_longitude"]
    )


def format_order_for_client(row) -> str:
    lines = [
        f"#{row['id']} | {row['service_name'] or UNKNOWN} - {row['service_type_name'] or UNKNOWN}",
        f"Holat: {OrderStatus.label(row['status'])}",
    ]
    master = _master_name(row)
    if master and row["status"] in OrderStatus.OPEN:
        lines.append(f"Usta: {master}, {row['master_phone']}")
    lines.append(f"Sana: {fmt_dt(row['created_at'])}")
    return "\n".join(lines)


def format_order_for_admin(row) -> str:
    client = row["client_first_name"] or "Mijoz"
    if row["client_username"]:
        client += f" (@{row['client_username']})"
    lines = [
        f"ID #{row['id']} | {OrderStatus.label(row['status'])}",
        f"{row['service_name'] or UNKNOWN} - {row['service_type_name'] or UNKNOWN}",
        f"Mijoz: {client}, {row['user_phone']}",
        f"Manzil: {_order_location(row)}",
        f"Usta: {_master_name(row) or 'biriktirilmagan'}",
        f"Sana: {fmt_dt(row['created_at'])}",
    ]
    return "\n".join(lines)


def format_order_for_master(row) -> str:
    text = messages.MASTER_NEW_ORDER.format(
        order_id=row["id"],
        client_name=row["client_first_name"] or "Mijoz",
        client_phone=row["user_phone"],
        service=row["service_name"] or UNKNOWN,
        service_type=row["service_type_name"] or UNKNOWN,
        location=_order_location(row),
        time=fmt_dt(row["created_at"]),
    )
    return f"{text}\n\nHolat: {OrderStatus.label(row['status'])}"


# ============================================================
# SERVICES (BUSINESS LOGIC)
# ============================================================


async def safe_send(bot: Bot, chat_id: int, text: str, **kwargs) -> bool:
    try:
        await bot.send_message(chat_id, clip(text), **kwargs)
        return True
    except TelegramAPIError as e:
        logger.warning("Message to %s failed: %s", chat_id, e)
        return False


async def notify_admins(bot: Bot, text: str):
    for admin_id in ADMIN_IDS:
        await safe_send(bot, admin_id, text)


class OrderService:
    async def create_order(
        self,
        user_id: int,
        service_id: int,
        service_type_id: int,
        user_phone: str,
        location_latitude: Optional[float] = None,
        location_longitude: Optional[float] = None,
        location_address: Optional[str] = None,
    ) -> Tuple[Order, Optional[Master]]:
        async with db.transaction() as conn:
            master = await master_repo.pick_for_service(service_id, conn=conn)
            row = await conn.fetchrow(
                """
                INSERT INTO orders (
                    user_id, service_id, service_type_id, user_phone,
                    location_latitude, location_longitude, location_address,
                    master_id, status
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
                RETURNING *
                """,
                user_id,
                service_id,
                service_type_id,
                user_phone,
                to_decimal(location_latitude),
                to_decimal(location_longitude),
                location_address,
                master.id if master else None,
                OrderStatus.ASSIGNED if master else OrderStatus.PENDING,
            )
        return _row_to_order(row), master

    async def send_to_master(self, bot: Bot, order_id: int) -> bool:
        """Biriktirilgan ustaga buyurtmani (amal tugmalari bilan) yuboradi."""
        row = await order_repo.get_details(order_id)
        if not row or not row["master_telegram_id"]:
            return False

        chat_id = row["master_telegram_id"]
        sent = await safe_send(
            bot,
            chat_id,
            format_order_for_master(row),
            reply_markup=keyboards.master_order_actions(row["id"], row["status"]),
        )
        if sent and row["location_latitude"] is not None and row["location_longitude"] is not None:
            try:
                await bot.send_location(
                    chat_id,
                    latitude=float(row["location_latitude"]),
                    longitude=float(row["location_longitude"]),
                )
            except TelegramAPIError as e:
                logger.warning("Location to master %s failed: %s", chat_id, e)
        return sent

    async def notify_admins_new_order(self, bot: Bot, order_id: int, master_notified: bool):
        row = await order_repo.get_details(order_id)
        if not row:
            return
        if row["master_id"] is None:
            notify_status = "usta yo'q, buyurtmani qo'lda biriktiring"
        elif master_notified:
            notify_status = "yuborildi"
        elif row["master_telegram_id"] is None:
            notify_status = "yuborilmadi (usta /usta orqali Telegram'ini bog'lamagan)"
        else:
            notify_status = "yuborilmadi (usta botni bloklagan bo'lishi mumkin)"
        await notify_admins(
            bot,
            messages.ADMIN_NEW_ORDER.format(
                details=format_order_for_admin(row), notify_status=notify_status
            ),
        )

    async def reject(self, bot: Bot, order_id: int, master: Master) -> bool:
        """Usta rad etsa, buyurtma boshqa bo'sh ustaga o'tkaziladi."""
        async with db.transaction() as conn:
            row = await conn.fetchrow(
                """
                UPDATE orders SET master_id = NULL, status = $3
                WHERE id = $1 AND master_id = $2 AND status = ANY($4::text[])
                RETURNING *
                """,
                order_id,
                master.id,
                OrderStatus.PENDING,
                list(OrderStatus.WAITING_MASTER),
            )
            if not row:
                return False
            await conn.execute(
                """
                INSERT INTO order_rejections (order_id, master_id) VALUES ($1, $2)
                ON CONFLICT DO NOTHING
                """,
                order_id,
                master.id,
            )
            new_master = None
            if row["service_id"] is not None:
                new_master = await master_repo.pick_for_service(
                    row["service_id"], order_id=order_id, conn=conn
                )
            if new_master:
                await conn.execute(
                    "UPDATE orders SET master_id = $1, status = $2 WHERE id = $3",
                    new_master.id,
                    OrderStatus.ASSIGNED,
                    order_id,
                )

        client_id = row["user_id"]
        if new_master:
            await self.send_to_master(bot, order_id)
            if client_id:
                await safe_send(
                    bot,
                    client_id,
                    messages.CLIENT_REASSIGNED.format(
                        order_id=order_id,
                        master_name=new_master.full_name,
                        master_phone=new_master.phone_number,
                    ),
                )
        elif client_id:
            await safe_send(bot, client_id, messages.CLIENT_NO_MASTER.format(order_id=order_id))

        await notify_admins(
            bot,
            messages.ADMIN_MASTER_REJECTED.format(
                master_name=master.full_name,
                order_id=order_id,
                new_master=new_master.full_name if new_master else "topilmadi, qo'lda biriktiring",
            ),
        )
        return True


order_service = OrderService()

# ============================================================
# MIDDLEWARE
# ============================================================


class AdminMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        user = getattr(event, "from_user", None)
        if user is None or user.id not in ADMIN_IDS:
            if isinstance(event, CallbackQuery):
                await event.answer(messages.NO_ADMIN_RIGHTS, show_alert=True)
            elif isinstance(event, Message):
                await event.answer(messages.NO_ADMIN_RIGHTS)
            return None
        return await handler(event, data)


# ============================================================
# HANDLER HELPERS
# ============================================================


async def safe_edit(
    callback: CallbackQuery, text: str, reply_markup: Optional[InlineKeyboardMarkup] = None
):
    """Xabarni tahrirlaydi; imkoni bo'lmasa yangi xabar yuboradi."""
    text = clip(text)
    if isinstance(callback.message, Message):
        try:
            await callback.message.edit_text(text, reply_markup=reply_markup)
            return
        except TelegramBadRequest as e:
            if "message is not modified" in str(e):
                return
            logger.info("edit_text failed, sending new message: %s", e)
    await callback.bot.send_message(callback.from_user.id, text, reply_markup=reply_markup)


# Matnli handlerlar buyruqlarni (/admin, /usta ...) "yutib" yubormasligi uchun.
NOT_COMMAND = ~F.text.startswith("/")


def total_pages(total: int) -> int:
    return max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)


# Bir vaqtda ikki marta "Tasdiqlash" bosilganda ikkita buyurtma yaratilmasligi uchun.
_confirming_users: Set[int] = set()

# ============================================================
# HANDLERS - COMMON
# ============================================================

common_router = Router(name="common")


@common_router.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext, bot: Bot):
    await state.clear()
    user = message.from_user

    await user_repo.get_or_create(
        telegram_id=user.id, username=user.username, first_name=user.first_name
    )
    await message.answer(messages.WELCOME, reply_markup=keyboards.main_menu())

    # Admin ustani username bilan kiritgan bo'lsa, /start da avtomatik bog'lanadi.
    if user.username:
        master = await master_repo.link_by_username(user.id, user.username)
        if master:
            await message.answer(messages.MASTER_LINKED.format(name=master.full_name))
            await notify_admins(bot, messages.ADMIN_MASTER_LINKED.format(name=master.full_name))


@common_router.message(F.text.in_({messages.BTN_MAIN_MENU, messages.BTN_CANCEL}))
@common_router.message(Command("cancel"))
async def main_menu(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(messages.MAIN_MENU, reply_markup=keyboards.main_menu())


# ============================================================
# HANDLERS - MASTER
# ============================================================

master_router = Router(name="master")


@master_router.message(Command("usta"))
async def cmd_master(message: Message, state: FSMContext):
    master = await master_repo.get_by_telegram_id(message.from_user.id)
    if master and master.is_active:
        await state.clear()
        await message.answer(messages.MASTER_ALREADY_LINKED.format(name=master.full_name))
        return
    await message.answer(messages.MASTER_LINK_ASK, reply_markup=keyboards.contact_request())
    await state.set_state(MasterLinkStates.waiting_contact)


@master_router.message(F.contact, MasterLinkStates.waiting_contact)
async def master_contact(message: Message, state: FSMContext, bot: Bot):
    contact = message.contact
    if contact.user_id != message.from_user.id:
        await message.answer(messages.NOT_OWN_CONTACT)
        return

    await state.clear()
    phone = normalize_phone(contact.phone_number, strict=False)
    master = await master_repo.link_by_phone(message.from_user.id, phone) if phone else None
    if not master:
        await message.answer(messages.MASTER_LINK_NOT_FOUND, reply_markup=keyboards.main_menu())
        return

    await message.answer(
        messages.MASTER_LINKED.format(name=master.full_name), reply_markup=keyboards.main_menu()
    )
    await notify_admins(bot, messages.ADMIN_MASTER_LINKED.format(name=master.full_name))


@master_router.message(MasterLinkStates.waiting_contact, NOT_COMMAND)
async def master_contact_expected(message: Message):
    await message.answer(messages.MASTER_LINK_ASK, reply_markup=keyboards.contact_request())


async def _active_master(callback: CallbackQuery) -> Optional[Master]:
    master = await master_repo.get_by_telegram_id(callback.from_user.id)
    if not master or not master.is_active:
        await callback.answer(messages.MASTER_NOT_ACTIVE, show_alert=True)
        return None
    return master


@master_router.callback_query(F.data.startswith("mo_accept_"))
async def master_accept(callback: CallbackQuery, bot: Bot):
    order_id = parse_id(callback.data, "mo_accept_")
    master = await _active_master(callback)
    if master is None or order_id is None:
        return

    order = await order_repo.transition(
        order_id, OrderStatus.ACCEPTED, OrderStatus.WAITING_MASTER, master_id=master.id
    )
    if not order:
        await callback.answer(messages.MASTER_ORDER_UNAVAILABLE, show_alert=True)
        return

    row = await order_repo.get_details(order_id)
    await safe_edit(
        callback,
        format_order_for_master(row),
        keyboards.master_order_actions(order_id, row["status"]),
    )
    await safe_send(
        bot,
        order.user_id,
        messages.CLIENT_ACCEPTED.format(
            order_id=order_id, master_name=master.full_name, master_phone=master.phone_number
        ),
    )
    await callback.answer()


@master_router.callback_query(F.data.startswith("mo_reject_"))
async def master_reject(callback: CallbackQuery, bot: Bot):
    order_id = parse_id(callback.data, "mo_reject_")
    master = await _active_master(callback)
    if master is None or order_id is None:
        return

    if not await order_service.reject(bot, order_id, master):
        await callback.answer(messages.MASTER_ORDER_UNAVAILABLE, show_alert=True)
        return

    await safe_edit(callback, messages.MASTER_REJECTED.format(order_id=order_id))
    await callback.answer()


@master_router.callback_query(F.data.startswith("mo_done_"))
async def master_done(callback: CallbackQuery, bot: Bot):
    order_id = parse_id(callback.data, "mo_done_")
    master = await _active_master(callback)
    if master is None or order_id is None:
        return

    order = await order_repo.transition(
        order_id, OrderStatus.DONE, [OrderStatus.ACCEPTED], master_id=master.id
    )
    if not order:
        await callback.answer(messages.MASTER_ORDER_UNAVAILABLE, show_alert=True)
        return

    row = await order_repo.get_details(order_id)
    await safe_edit(callback, format_order_for_master(row))
    await safe_send(bot, order.user_id, messages.CLIENT_DONE.format(order_id=order_id))
    await callback.answer()


# ============================================================
# HANDLERS - ORDER (USER)
# ============================================================

order_router = Router(name="order")


async def _send_services(message: Message, state: FSMContext):
    services = await service_repo.get_all_services()
    if not services:
        await state.clear()
        await message.answer(messages.NO_SERVICES, reply_markup=keyboards.main_menu())
        return
    await message.answer(messages.SELECT_SERVICE, reply_markup=keyboards.services(services))
    await state.set_state(OrderStates.choosing_service)


@order_router.message(F.text == messages.BTN_ORDER)
async def start_order(message: Message, state: FSMContext):
    await state.clear()
    await user_repo.get_or_create(
        telegram_id=message.from_user.id,
        username=message.from_user.username,
        first_name=message.from_user.first_name,
    )
    await _send_services(message, state)


@order_router.message(F.text == messages.BTN_MY_ORDERS)
async def my_orders(message: Message, state: FSMContext):
    await state.clear()
    text, markup = await _render_my_orders(message.from_user.id)
    await message.answer(text, reply_markup=markup or keyboards.main_menu())


async def _render_my_orders(user_id: int) -> Tuple[str, Optional[InlineKeyboardMarkup]]:
    rows = await order_repo.list_details_by_user(user_id, MY_ORDERS_LIMIT)
    if not rows:
        return messages.NO_MY_ORDERS, None
    text = messages.MY_ORDERS_HEADER + "\n\n".join(format_order_for_client(r) for r in rows)
    cancellable = [r["id"] for r in rows if r["status"] in OrderStatus.OPEN]
    return clip(text), keyboards.my_orders(cancellable)


@order_router.callback_query(F.data.startswith("uc_ask_"))
async def user_cancel_ask(callback: CallbackQuery):
    order_id = parse_id(callback.data, "uc_ask_")
    if order_id is None:
        await callback.answer()
        return
    await safe_edit(
        callback,
        messages.CANCEL_ORDER_ASK.format(order_id=order_id),
        keyboards.confirm_user_cancel(order_id),
    )
    await callback.answer()


@order_router.callback_query(F.data == "uc_no")
async def user_cancel_no(callback: CallbackQuery):
    text, markup = await _render_my_orders(callback.from_user.id)
    await safe_edit(callback, text, markup)
    await callback.answer()


@order_router.callback_query(F.data.startswith("uc_yes_"))
async def user_cancel_yes(callback: CallbackQuery, bot: Bot):
    order_id = parse_id(callback.data, "uc_yes_")
    order = None
    if order_id is not None:
        order = await order_repo.transition(
            order_id, OrderStatus.CANCELLED, OrderStatus.OPEN, user_id=callback.from_user.id
        )
    if not order:
        await callback.answer(messages.CANCEL_ORDER_FAILED, show_alert=True)
    else:
        await callback.answer(messages.CANCEL_ORDER_DONE.format(order_id=order_id))
        if order.master_id:
            master = await master_repo.get_by_id(order.master_id)
            if master and master.telegram_id:
                await safe_send(
                    bot, master.telegram_id, messages.MASTER_ORDER_CANCELLED.format(order_id=order_id)
                )
        await notify_admins(bot, messages.ADMIN_ORDER_CANCELLED.format(order_id=order_id))

    text, markup = await _render_my_orders(callback.from_user.id)
    await safe_edit(callback, text, markup)


@order_router.callback_query(F.data.startswith("service_"), OrderStates.choosing_service)
async def service_selected(callback: CallbackQuery, state: FSMContext):
    service_id = parse_id(callback.data, "service_")
    service = await service_repo.get_service_by_id(service_id)
    if not service:
        await callback.answer(messages.STALE_BUTTON, show_alert=True)
        return

    service_types = await service_repo.get_service_types(service.id)
    if not service_types:
        await callback.answer(messages.NO_SERVICE_TYPES, show_alert=True)
        return

    await state.update_data(service_id=service.id)
    await safe_edit(callback, messages.SELECT_SERVICE_TYPE, keyboards.service_types(service_types))
    await state.set_state(OrderStates.choosing_service_type)
    await callback.answer()


@order_router.callback_query(F.data == "back_to_services", OrderStates.choosing_service_type)
async def back_to_services(callback: CallbackQuery, state: FSMContext):
    services = await service_repo.get_all_services()
    await safe_edit(callback, messages.SELECT_SERVICE, keyboards.services(services))
    await state.set_state(OrderStates.choosing_service)
    await callback.answer()


@order_router.callback_query(F.data.startswith("type_"), OrderStates.choosing_service_type)
async def service_type_selected(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    service_type = await service_repo.get_service_type_by_id(parse_id(callback.data, "type_"))
    # Ish turi aynan tanlangan xizmatga tegishli ekanini tekshiramiz.
    if not service_type or service_type.service_id != data.get("service_id"):
        await callback.answer(messages.STALE_BUTTON, show_alert=True)
        return

    service = await service_repo.get_service_by_id(service_type.service_id)
    await state.update_data(service_type_id=service_type.id)

    # Eski inline tugmalarni olib tashlaymiz, aks holda ular qayta bosilishi mumkin.
    await safe_edit(
        callback,
        messages.SERVICE_CHOSEN.format(
            service=service.name if service else "", service_type=service_type.name
        ),
    )
    await callback.bot.send_message(
        callback.from_user.id, messages.SEND_LOCATION, reply_markup=keyboards.location_request()
    )
    await state.set_state(OrderStates.waiting_location)
    await callback.answer()


@order_router.message(F.text == messages.BTN_BACK, OrderStates.waiting_location)
async def back_to_service_types(message: Message, state: FSMContext):
    data = await state.get_data()
    service_types = await service_repo.get_service_types(data.get("service_id", 0))
    if not service_types:
        await message.answer(messages.MAIN_MENU, reply_markup=keyboards.main_menu())
        await _send_services(message, state)
        return
    # Avval reply-klaviaturani bosh menyuga qaytaramiz, keyin inline tanlov.
    await message.answer(messages.BTN_BACK, reply_markup=keyboards.main_menu())
    await message.answer(
        messages.SELECT_SERVICE_TYPE, reply_markup=keyboards.service_types(service_types)
    )
    await state.set_state(OrderStates.choosing_service_type)


@order_router.message(F.location, OrderStates.waiting_location)
async def location_received(message: Message, state: FSMContext):
    location = message.location
    await state.update_data(
        location_latitude=location.latitude,
        location_longitude=location.longitude,
        location_address=None,
    )
    await _ask_phone(message, state)


@order_router.message(F.text, NOT_COMMAND, OrderStates.waiting_location)
async def location_text_received(message: Message, state: FSMContext):
    address = message.text.strip()
    if len(address) < ADDRESS_MIN_LEN:
        await message.answer(messages.ADDRESS_TOO_SHORT)
        return
    if len(address) > ADDRESS_MAX_LEN:
        await message.answer(messages.ADDRESS_TOO_LONG)
        return

    await state.update_data(
        location_latitude=None,
        location_longitude=None,
        location_address=address,
    )
    await _ask_phone(message, state)


@order_router.message(OrderStates.waiting_location, NOT_COMMAND)
async def location_expected(message: Message):
    await message.answer(messages.LOCATION_EXPECTED, reply_markup=keyboards.location_request())


async def _ask_phone(message: Message, state: FSMContext):
    user = await user_repo.get_by_telegram_id(message.from_user.id)
    saved_phone = user.phone_number if user else None
    await state.update_data(saved_phone=saved_phone)
    await message.answer(messages.SEND_PHONE, reply_markup=keyboards.phone_request(saved_phone))
    await state.set_state(OrderStates.waiting_phone)


@order_router.message(F.text == messages.BTN_BACK, OrderStates.waiting_phone)
async def back_to_location(message: Message, state: FSMContext):
    await message.answer(messages.SEND_LOCATION, reply_markup=keyboards.location_request())
    await state.set_state(OrderStates.waiting_location)


@order_router.message(F.contact, OrderStates.waiting_phone)
async def contact_received(message: Message, state: FSMContext):
    contact = message.contact
    if contact.user_id != message.from_user.id:
        await message.answer(messages.NOT_OWN_CONTACT)
        return

    phone = normalize_phone(contact.phone_number, strict=False)
    if not phone:
        await message.answer(messages.ERROR_INVALID_PHONE)
        return

    # O'z raqami bo'lgani uchun keyingi buyurtmalarda taklif qilish uchun saqlaymiz.
    await user_repo.update_phone(message.from_user.id, phone)
    await state.update_data(user_phone=phone)
    await show_order_confirmation(message, state)


@order_router.message(F.text, NOT_COMMAND, OrderStates.waiting_phone)
async def phone_text_received(message: Message, state: FSMContext):
    text = message.text.strip()
    data = await state.get_data()
    # Saqlangan raqam tugmasi bosilgan bo'lsa, uni o'zgarishsiz qabul qilamiz.
    phone = text if text == data.get("saved_phone") else normalize_phone(text)
    if not phone:
        await message.answer(messages.ERROR_INVALID_PHONE)
        return

    await state.update_data(user_phone=phone)
    await show_order_confirmation(message, state)


@order_router.message(OrderStates.waiting_phone, NOT_COMMAND)
async def phone_expected(message: Message):
    await message.answer(messages.ERROR_INVALID_PHONE)


async def show_order_confirmation(message: Message, state: FSMContext):
    data = await state.get_data()
    service = await service_repo.get_service_by_id(data.get("service_id"))
    service_type = await service_repo.get_service_type_by_id(data.get("service_type_id"))
    if not service or not service_type:
        await state.clear()
        await message.answer(messages.ORDER_SESSION_EXPIRED, reply_markup=keyboards.main_menu())
        return

    confirmation_text = messages.CONFIRM_ORDER.format(
        service=service.name,
        service_type=service_type.name,
        location=location_text(
            data.get("location_address"),
            data.get("location_latitude"),
            data.get("location_longitude"),
        ),
        phone=data["user_phone"],
    )

    # Reply-klaviaturani bosh menyuga qaytaramiz, tasdiqlash esa inline tugmalar orqali.
    await message.answer(messages.MAIN_MENU, reply_markup=keyboards.main_menu())
    await message.answer(confirmation_text, reply_markup=keyboards.confirm_order())
    await state.set_state(OrderStates.confirming_order)


@order_router.callback_query(F.data == "confirm_yes", OrderStates.confirming_order)
async def confirm_order(callback: CallbackQuery, state: FSMContext, bot: Bot):
    user = callback.from_user
    if user.id in _confirming_users:
        await callback.answer(messages.ORDER_IN_PROGRESS)
        return

    _confirming_users.add(user.id)
    try:
        data = await state.get_data()
        await state.clear()

        if not all(k in data for k in ("service_id", "service_type_id", "user_phone")):
            await callback.answer(messages.ORDER_SESSION_EXPIRED, show_alert=True)
            return

        # Foydalanuvchi bazada bo'lmasa (FK xatosi oldini olish), yaratamiz.
        await user_repo.get_or_create(user.id, user.username, user.first_name)

        order, master = await order_service.create_order(
            user_id=user.id,
            service_id=data["service_id"],
            service_type_id=data["service_type_id"],
            user_phone=data["user_phone"],
            location_latitude=data.get("location_latitude"),
            location_longitude=data.get("location_longitude"),
            location_address=data.get("location_address"),
        )

        master_notified = False
        if master:
            master_notified = await order_service.send_to_master(bot, order.id)
            username_line = (
                f"Telegram: @{master.telegram_username}\n" if master.telegram_username else ""
            )
            success_message = messages.ORDER_SUCCESS.format(
                order_id=order.id,
                master_name=master.full_name,
                master_phone=master.phone_number,
                username_line=username_line,
            )
        else:
            success_message = messages.ORDER_NO_MASTER.format(order_id=order.id)

        await safe_edit(callback, success_message)
        await callback.answer()
        await order_service.notify_admins_new_order(bot, order.id, master_notified)
    finally:
        _confirming_users.discard(user.id)


@order_router.callback_query(F.data == "confirm_no", OrderStates.confirming_order)
async def cancel_order(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await safe_edit(callback, messages.ORDER_CANCELLED_BY_USER)
    await callback.answer()


# ============================================================
# HANDLERS - ADMIN
# ============================================================

admin_router = Router(name="admin")
admin_router.message.middleware(AdminMiddleware())
admin_router.callback_query.middleware(AdminMiddleware())


@admin_router.message(Command("admin"))
async def admin_panel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(messages.ADMIN_PANEL, reply_markup=keyboards.admin_panel())


@admin_router.callback_query(F.data == "back_to_admin")
async def back_to_admin(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await safe_edit(callback, messages.ADMIN_PANEL, keyboards.admin_panel())
    await callback.answer()


# --- Usta qo'shish ---


def _valid_name(text: str) -> Optional[str]:
    text = text.strip()
    return text if 0 < len(text) <= NAME_MAX_LEN else None


@admin_router.callback_query(F.data == "admin_add_master")
async def add_master_start(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.bot.send_message(
        callback.from_user.id, messages.MASTER_ADD_FIRST_NAME, reply_markup=keyboards.cancel()
    )
    await state.set_state(AdminStates.waiting_master_first_name)
    await callback.answer()


@admin_router.message(AdminStates.waiting_master_first_name, F.text, NOT_COMMAND)
async def master_first_name(message: Message, state: FSMContext):
    name = _valid_name(message.text)
    if not name:
        await message.answer(messages.INVALID_NAME)
        return
    await state.update_data(first_name=name)
    await message.answer(messages.MASTER_ADD_LAST_NAME)
    await state.set_state(AdminStates.waiting_master_last_name)


@admin_router.message(AdminStates.waiting_master_last_name, F.text, NOT_COMMAND)
async def master_last_name(message: Message, state: FSMContext):
    name = _valid_name(message.text)
    if not name:
        await message.answer(messages.INVALID_NAME)
        return
    await state.update_data(last_name=name)
    await message.answer(messages.MASTER_ADD_USERNAME, reply_markup=keyboards.skip_or_cancel())
    await state.set_state(AdminStates.waiting_master_username)


@admin_router.message(AdminStates.waiting_master_username, F.text)
async def master_username(message: Message, state: FSMContext):
    text = message.text.strip()
    username = None
    if text not in (messages.BTN_SKIP, "/skip"):
        if text.startswith("/"):
            await message.answer(messages.MASTER_ADD_USERNAME)
            return
        username = text.lstrip("@")
        if not re.fullmatch(r"[A-Za-z0-9_]{5,32}", username):
            await message.answer(messages.INVALID_USERNAME)
            return

    await state.update_data(username=username)
    await message.answer(messages.MASTER_ADD_PHONE, reply_markup=keyboards.cancel())
    await state.set_state(AdminStates.waiting_master_phone)


@admin_router.message(AdminStates.waiting_master_phone, F.text, NOT_COMMAND)
async def master_phone(message: Message, state: FSMContext):
    phone = normalize_phone(message.text)
    if not phone:
        await message.answer(messages.ERROR_INVALID_PHONE)
        return
    if await master_repo.active_phone_exists(phone):
        await message.answer(messages.MASTER_PHONE_EXISTS)
        return

    services = await service_repo.get_all_services()
    if not services:
        await state.clear()
        await message.answer(messages.NO_SERVICES, reply_markup=keyboards.main_menu())
        return

    await state.update_data(phone=phone, selected_services=[])
    await message.answer(
        messages.MASTER_ADD_SERVICES, reply_markup=keyboards.services_selection(services, [])
    )
    await state.set_state(AdminStates.waiting_master_services)


@admin_router.message(
    StateFilter(
        AdminStates.waiting_master_first_name,
        AdminStates.waiting_master_last_name,
        AdminStates.waiting_master_username,
        AdminStates.waiting_master_phone,
    ),
    NOT_COMMAND,
)
async def master_text_expected(message: Message):
    await message.answer(messages.TEXT_EXPECTED)


@admin_router.callback_query(F.data.startswith("ms_toggle_"), AdminStates.waiting_master_services)
async def master_service_toggle(callback: CallbackQuery, state: FSMContext):
    service_id = parse_id(callback.data, "ms_toggle_")
    data = await state.get_data()
    selected = list(data.get("selected_services", []))
    if service_id in selected:
        selected.remove(service_id)
    elif service_id is not None:
        selected.append(service_id)
    await state.update_data(selected_services=selected)

    services = await service_repo.get_all_services()
    if isinstance(callback.message, Message):
        await callback.message.edit_reply_markup(
            reply_markup=keyboards.services_selection(services, selected)
        )
    await callback.answer()


@admin_router.callback_query(F.data == "ms_done", AdminStates.waiting_master_services)
async def master_services_done(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    valid_ids = {s.id for s in await service_repo.get_all_services()}
    service_ids = [sid for sid in data.get("selected_services", []) if sid in valid_ids]
    if not service_ids:
        await callback.answer(messages.NO_SERVICE_SELECTED, show_alert=True)
        return
    if not all(k in data for k in ("first_name", "last_name", "phone")):
        await state.clear()
        await callback.answer(messages.ORDER_SESSION_EXPIRED, show_alert=True)
        return

    master = await master_repo.create(
        first_name=data["first_name"],
        last_name=data["last_name"],
        phone_number=data["phone"],
        telegram_username=data.get("username"),
        service_ids=service_ids,
    )
    await state.clear()

    username_hint = (
        f" (yoki @{master.telegram_username} akkauntidan /start bosishi)"
        if master.telegram_username
        else ""
    )
    await safe_edit(
        callback,
        messages.MASTER_ADDED.format(
            name=master.full_name, phone=master.phone_number, username_hint=username_hint
        ),
        keyboards.back_to_admin(),
    )
    await callback.bot.send_message(
        callback.from_user.id, messages.MAIN_MENU, reply_markup=keyboards.main_menu()
    )
    await callback.answer()


# --- Usta o'chirish / tiklash ---


@admin_router.callback_query(F.data == "admin_delete_master")
async def delete_master_start(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    masters = await master_repo.get_list(active=True)
    if not masters:
        await callback.answer(messages.NO_MASTERS, show_alert=True)
        return
    await safe_edit(
        callback, messages.SELECT_MASTER_TO_DELETE, keyboards.masters_list(masters, "del_master_")
    )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("del_master_"))
async def delete_master_ask(callback: CallbackQuery):
    master_id = parse_id(callback.data, "del_master_")
    master = await master_repo.get_by_id(master_id) if master_id is not None else None
    if not master or not master.is_active:
        await callback.answer(messages.MASTER_NOT_FOUND, show_alert=True)
        return

    open_count = await master_repo.open_orders_count(master.id)
    open_orders = (
        f"\n\nDiqqat: ustada {open_count} ta ochiq buyurtma bor." if open_count else ""
    )
    await safe_edit(
        callback,
        messages.CONFIRM_DELETE_MASTER.format(name=master.full_name, open_orders=open_orders),
        keyboards.confirm_delete_master(master.id),
    )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("del_yes_"))
async def delete_master_confirm(callback: CallbackQuery):
    master_id = parse_id(callback.data, "del_yes_")
    master = await master_repo.get_by_id(master_id) if master_id is not None else None
    if not master or not await master_repo.set_active(master.id, False):
        await callback.answer(messages.MASTER_NOT_FOUND, show_alert=True)
        return
    await safe_edit(
        callback, messages.MASTER_DELETED.format(name=master.full_name), keyboards.back_to_admin()
    )
    await callback.answer()


@admin_router.callback_query(F.data == "admin_restore_master")
async def restore_master_start(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    masters = await master_repo.get_list(active=False)
    if not masters:
        await callback.answer(messages.NO_INACTIVE_MASTERS, show_alert=True)
        return
    await safe_edit(
        callback,
        messages.SELECT_MASTER_TO_RESTORE,
        keyboards.masters_list(masters, "restore_master_"),
    )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("restore_master_"))
async def restore_master(callback: CallbackQuery):
    master_id = parse_id(callback.data, "restore_master_")
    master = await master_repo.get_by_id(master_id) if master_id is not None else None
    if not master or not await master_repo.set_active(master.id, True):
        await callback.answer(messages.MASTER_NOT_FOUND, show_alert=True)
        return
    await safe_edit(
        callback, messages.MASTER_RESTORED.format(name=master.full_name), keyboards.back_to_admin()
    )
    await callback.answer()


# --- Ro'yxatlar (sahifalab) ---


def _format_master(master: Master) -> str:
    status = "FAOL" if master.is_active else "O'CHIRILGAN"
    lines = [
        f"{status} | {master.full_name}",
        master.phone_number,
    ]
    if master.telegram_username:
        lines.append(f"@{master.telegram_username}")
    lines.append(
        "Telegram: bog'langan" if master.telegram_id else "Telegram: bog'lanmagan (/usta)"
    )
    if master.service_names:
        lines.append(", ".join(master.service_names))
    return "\n".join(lines)


@admin_router.callback_query(F.data.startswith("masters_page_"))
async def list_masters(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    page = parse_id(callback.data, "masters_page_") or 0
    total = await master_repo.count()
    if not total:
        await callback.answer(messages.NO_MASTERS, show_alert=True)
        return

    pages = total_pages(total)
    page = min(page, pages - 1)
    masters = await master_repo.get_list(limit=PAGE_SIZE, offset=page * PAGE_SIZE)
    text = messages.MASTERS_LIST.format(page=page + 1, pages=pages) + "\n\n".join(
        _format_master(m) for m in masters
    )
    await safe_edit(callback, text, keyboards.pager("masters_page_", page, pages))
    await callback.answer()


@admin_router.callback_query(F.data.startswith("orders_page_"))
async def list_orders(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    page = parse_id(callback.data, "orders_page_") or 0
    total = await order_repo.count()
    if not total:
        await callback.answer(messages.NO_ORDERS, show_alert=True)
        return

    pages = total_pages(total)
    page = min(page, pages - 1)
    rows = await order_repo.list_details(limit=PAGE_SIZE, offset=page * PAGE_SIZE)
    text = messages.ORDERS_LIST.format(page=page + 1, pages=pages) + "\n\n".join(
        format_order_for_admin(r) for r in rows
    )
    await safe_edit(callback, text, keyboards.pager("orders_page_", page, pages))
    await callback.answer()


# ============================================================
# HANDLERS - FALLBACK
# ============================================================

fallback_router = Router(name="fallback")


@fallback_router.callback_query()
async def stale_callback(callback: CallbackQuery):
    # Eski yoki boshqa holatdagi tugma: javob bermasak, tugmada "loading" qotib qoladi.
    await callback.answer(messages.STALE_BUTTON)


@fallback_router.message()
async def unknown_message(message: Message, state: FSMContext):
    if await state.get_state() is not None:
        await message.answer(messages.USE_BUTTONS)
    else:
        await message.answer(messages.UNKNOWN_INPUT, reply_markup=keyboards.main_menu())


async def on_error(event: ErrorEvent) -> bool:
    logger.error("Update handling failed: %r", event.exception, exc_info=event.exception)
    update = event.update
    try:
        if update.callback_query:
            await update.callback_query.answer(messages.ERROR_GENERAL, show_alert=True)
        elif update.message:
            await update.message.answer(messages.ERROR_GENERAL)
    except TelegramAPIError:
        pass
    return True


# ============================================================
# MAIN
# ============================================================


def build_storage() -> BaseStorage:
    if settings.REDIS_URL:
        from aiogram.fsm.storage.redis import RedisStorage

        logger.info("Using Redis FSM storage")
        return RedisStorage.from_url(settings.REDIS_URL)
    return MemoryStorage()


async def on_startup(bot: Bot):
    logger.info("Starting bot...")
    if not ADMIN_IDS:
        logger.warning("ADMIN_IDS is empty: admin panel and admin notifications are disabled")
    await db.connect()
    try:
        await bot.set_my_commands(
            [
                BotCommand(command="start", description="Bosh menyu"),
                BotCommand(command="cancel", description="Amalni bekor qilish"),
                BotCommand(command="usta", description="Usta sifatida ro'yxatdan o'tish"),
            ]
        )
    except TelegramAPIError as e:
        logger.warning("set_my_commands failed: %s", e)
    logger.info("Bot started successfully")


async def on_shutdown():
    logger.info("Shutting down bot...")
    await db.disconnect()
    logger.info("Bot stopped successfully")


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher(storage=build_storage())
    # Bot faqat shaxsiy chatlarda ishlaydi.
    dp.message.filter(F.chat.type == "private")

    dp.include_routers(common_router, master_router, order_router, admin_router, fallback_router)
    dp.errors.register(on_error)
    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)
    return dp


async def main():
    bot = Bot(token=settings.BOT_TOKEN)
    dp = build_dispatcher()
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Bot stopped by user")
