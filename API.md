# API Documentation

Barcha kod `main.py` ichida. Quyidagi obyektlar modul darajasida yaratilgan va
boshqa joydan `import main` orqali ishlatilishi mumkin (masalan, testlarda).

## Repositories

### UserRepository (`user_repo`)

```python
# Upsert: bor bo'lsa username/first_name yangilanadi
user = await user_repo.get_or_create(telegram_id=123, username="john", first_name="John")
user = await user_repo.get_by_telegram_id(123)
await user_repo.update_phone(telegram_id=123, phone_number="+998901234567")
```

### ServiceRepository (`service_repo`)

```python
services = await service_repo.get_all_services()
service = await service_repo.get_service_by_id(1)           # None bo'lishi mumkin
types = await service_repo.get_service_types(service_id=1)
service_type = await service_repo.get_service_type_by_id(1)  # None bo'lishi mumkin
```

### MasterRepository (`master_repo`)

```python
# Usta va xizmatlari bitta tranzaksiyada yoziladi
master = await master_repo.create(
    first_name="Ali", last_name="Valiyev", phone_number="+998901234567",
    telegram_username="ali_usta", service_ids=[1, 2],
)

master = await master_repo.get_by_id(1)              # service_ids, service_names bilan
master = await master_repo.get_by_telegram_id(123)
masters = await master_repo.get_list(active=True)    # active=None -> hammasi
total = await master_repo.count(active=None)

await master_repo.set_active(1, False)               # o'chirish (soft delete)
await master_repo.set_active(1, True)                # tiklash

# Eng kam band faol usta (Telegram bog'langanlar ustun, rad etganlar chiqariladi)
master = await master_repo.pick_for_service(service_id=1, order_id=None)

# Ustaning Telegram akkauntini bog'lash
master = await master_repo.link_by_username(telegram_id=123, username="ali_usta")
master = await master_repo.link_by_phone(telegram_id=123, phone="+998901234567")
```

### OrderRepository (`order_repo`)

```python
row = await order_repo.get_details(order_id=1)   # xizmat, usta va mijoz nomlari bilan
rows = await order_repo.list_details(limit=10, offset=0)
rows = await order_repo.list_details_by_user(user_id=123, limit=10)
total = await order_repo.count()

# Atomar holat o'zgarishi: faqat kutilgan holatda va egasi mos bo'lsa
order = await order_repo.transition(
    order_id=1,
    new_status=OrderStatus.ACCEPTED,
    from_statuses=OrderStatus.WAITING_MASTER,
    master_id=5,
)
```

## OrderService (`order_service`)

```python
order, master = await order_service.create_order(
    user_id=123, service_id=1, service_type_id=1, user_phone="+998901234567",
    location_latitude=41.31, location_longitude=69.24,
)
sent = await order_service.send_to_master(bot, order.id)
await order_service.notify_admins_new_order(bot, order.id, master_notified=sent)

# Usta rad etsa: boshqa ustaga o'tkazadi, mijoz va adminlarni xabardor qiladi
await order_service.reject(bot, order_id=1, master=master)
```

## Buyurtma holatlari (`OrderStatus`)

| Holat | Ma'nosi |
|-------|---------|
| `pending` | Usta biriktirilmagan, admin kutilmoqda |
| `assigned` | Usta biriktirildi, javobi kutilmoqda |
| `accepted` | Usta qabul qildi |
| `done` | Bajarildi |
| `cancelled` | Mijoz bekor qildi |

## Yordamchi funksiyalar

```python
normalize_phone("90 123-45-67")             # "+998901234567"
normalize_phone("+79001234567")              # None (strict)
normalize_phone("+79001234567", strict=False)  # "+79001234567"
fmt_dt(datetime)                             # "18.12.2026 14:30" (Toshkent vaqti)
```

## FSM States

```python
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
```

## Callback data

| Prefiks | Kim | Ma'nosi |
|---------|-----|---------|
| `service_{id}`, `type_{id}`, `back_to_services` | mijoz | xizmat / ish turini tanlash |
| `confirm_yes`, `confirm_no` | mijoz | buyurtmani tasdiqlash |
| `uc_ask_{id}`, `uc_yes_{id}`, `uc_no` | mijoz | buyurtmani bekor qilish |
| `mo_accept_{id}`, `mo_reject_{id}`, `mo_done_{id}` | usta | buyurtma bilan ishlash |
| `admin_add_master`, `ms_toggle_{id}`, `ms_done` | admin | usta qo'shish |
| `admin_delete_master`, `del_master_{id}`, `del_yes_{id}` | admin | ustani o'chirish |
| `admin_restore_master`, `restore_master_{id}` | admin | ustani tiklash |
| `masters_page_{n}`, `orders_page_{n}`, `back_to_admin` | admin | ro'yxatlar |

## Routerlar tartibi

```python
dp.include_routers(common_router, master_router, order_router, admin_router, fallback_router)
```

- `common_router`: `/start`, `/cancel`, "Bekor qilish"
- `master_router`: `/usta` va ustaning buyurtma tugmalari
- `order_router`: buyurtma berish, "Mening buyurtmalarim"
- `admin_router`: `AdminMiddleware` bilan himoyalangan admin panel
- `fallback_router`: eskirgan tugmalar va tanilmagan xabarlar

Xatolar `on_error` orqali log qilinadi, foydalanuvchiga esa umumiy xato xabari yuboriladi.

## Configuration

```python
from main import settings

settings.BOT_TOKEN
settings.admin_ids_list   # [123456789, ...]
settings.REDIS_URL        # ixtiyoriy
```
