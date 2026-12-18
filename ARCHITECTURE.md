# Arxitektura hujjatlari

## 📐 Loyiha arxitekturasi

Loyiha Clean Architecture prinsiplariga asoslanib qurilgan.

### Qatlamlar

```
┌─────────────────────────────────────────┐
│         Handlers (Presentation)         │
│  - Telegram xabarlarini qabul qilish    │
│  - Foydalanuvchi bilan muloqot          │
└─────────────┬───────────────────────────┘
              │
┌─────────────▼───────────────────────────┐
│        Services (Business Logic)        │
│  - Buyurtmalarni yaratish logikasi      │
│  - Ustalarga xabar yuborish             │
└─────────────┬───────────────────────────┘
              │
┌─────────────▼───────────────────────────┐
│      Repositories (Data Access)         │
│  - Database CRUD operatsiyalari         │
│  - Ma'lumotlarni olish/saqlash          │
└─────────────┬───────────────────────────┘
              │
┌─────────────▼───────────────────────────┐
│         Database (PostgreSQL)           │
│  - Ma'lumotlar saqlash                  │
└─────────────────────────────────────────┘
```

## 🔄 FSM (Finite State Machine) Flow

### Buyurtma yaratish jarayoni

```
START
  ↓
[choosing_service] → Service tanlash
  ↓
[choosing_service_type] → Service type tanlash
  ↓
[waiting_location] → Lokatsiya yuborish
  ↓
[waiting_phone] → Telefon yuborish
  ↓
[confirming_order] → Buyurtmani tasdiqlash
  ↓
END (Order created, Master notified)
```

### Admin - Usta qo'shish jarayoni

```
START (/admin → add master)
  ↓
[waiting_master_first_name] → Ism kiritish
  ↓
[waiting_master_last_name] → Familiya kiritish
  ↓
[waiting_master_username] → Username kiritish (ixtiyoriy)
  ↓
[waiting_master_phone] → Telefon kiritish
  ↓
[waiting_master_services] → Xizmatlarni belgilash (inline checkbox)
  ↓
END (Master created) → usta /usta orqali Telegram'ini bog'laydi
```

Har bir bosqichda "Orqaga" oldingi bosqichga, "Bekor qilish" yoki `/cancel`
bosh menyuga qaytaradi.

### Buyurtma hayot sikli

```
                 usta bor                 usta "Qabul qilish"          usta "Bajarildi"
[yaratildi] ──────────────► assigned ─────────────────────► accepted ─────────────────► done
     │                         │
     │ usta yo'q               │ usta "Rad etish" → keyingi bo'sh ustaga (assigned)
     ▼                         ▼                   yoki usta qolmasa
  pending ◄────────────────────┘                   pending (adminlar xabardor qilinadi)

pending / assigned / accepted ── mijoz bekor qilsa ──► cancelled
```

Usta tanlash: shu xizmatni ko'rsatadigan faol ustalar orasidan avval Telegram'i
bog'langanlar, keyin ochiq buyurtmasi eng kam bo'lgani; shu buyurtmani avval
rad etganlar chiqarib tashlanadi.

## 🗄️ Database Schema

### ER Diagram

```
┌─────────────┐       ┌─────────────┐
│    users    │       │   orders    │
├─────────────┤       ├─────────────┤
│ id          │       │ id          │
│ telegram_id │◄──────┤ user_id     │
│ username    │       │ master_id   │───┐
│ first_name  │       │ service_id  │   │
│ phone       │       │ service_type│   │
└─────────────┘       │ location    │   │
                      │ phone       │   │
                      │ status      │   │
                      └─────────────┘   │
                                        │
┌─────────────┐       ┌─────────────┐  │
│  services   │       │   masters   │  │
├─────────────┤       ├─────────────┤  │
│ id          │       │ id          │◄─┘
│ name        │       │ first_name  │
└──────┬──────┘       │ last_name   │
       │              │ username    │
       │              │ phone       │
       │              │ telegram_id │
       │              └──────┬──────┘
       │                     │
       │   ┌─────────────────┴─────────────┐
       │   │   master_services (junction)  │
       │   ├───────────────────────────────┤
       └───┤ master_id                     │
           │ service_id                    │
           └───────────────────────────────┘
```

### Relationships

- **User → Orders**: One-to-Many (Bir foydalanuvchi ko'p buyurtma)
- **Master → Orders**: One-to-Many (Bir usta ko'p buyurtma)
- **Service → Orders**: One-to-Many
- **Master ↔ Services**: Many-to-Many (master_services orqali)
- **Order ↔ Master (rad etish)**: `order_rejections` - buyurtmani rad etgan ustalar

`orders.user_id` foydalanuvchining `telegram_id` siga bog'langan. Barcha vaqt
ustunlari `TIMESTAMPTZ`, botda Toshkent vaqtida (UTC+5) ko'rsatiladi.

## 📦 Kod tuzilishi

Butun bot `main.py` faylida, bo'limlarga ajratilgan:

| Bo'lim | Vazifasi |
|--------|----------|
| SETTINGS | `.env` dan sozlamalar (pydantic-settings) |
| HELPERS | `OrderStatus`, telefon normalizatsiyasi, sana formati |
| DATABASE | asyncpg pool va `transaction()` |
| MODELS / STATES | dataclass modellar va FSM holatlari |
| MESSAGES / KEYBOARDS | barcha matnlar va tugmalar (bitta joyda) |
| REPOSITORIES | `user_repo`, `service_repo`, `master_repo`, `order_repo` |
| SERVICES | `order_service`: yaratish, ustaga yuborish, rad etishda qayta biriktirish |
| MIDDLEWARE | `AdminMiddleware` |
| HANDLERS | common, master, order, admin, fallback routerlari |
| MAIN | storage (Memory yoki Redis), error handler, polling |

## 🔐 Xavfsizlik mexanizmlari

1. **Admin middleware**: Faqat `.env` dagi admin ID'lar admin funksiyalariga kiradi
2. **SQL Injection himoyasi**: asyncpg parameterized queries ishlatadi
3. **Environment variables**: Maxfiy ma'lumotlar `.env` faylda
4. **Input validation**: telefon (+998 formatga keltiriladi), manzil uzunligi, ism, username
5. **Egalik tekshiruvi**: usta faqat o'ziga biriktirilgan, mijoz faqat o'z buyurtmasini o'zgartira oladi;
   holat o'zgarishlari bitta atomar `UPDATE ... WHERE status = ...` bilan
6. **Kontakt tekshiruvi**: `/usta` va buyurtmada faqat foydalanuvchining o'z kontakti qabul qilinadi
7. **Faqat shaxsiy chat**: guruhlardagi xabarlar e'tiborga olinmaydi

## 🚀 Scalability

Loyiha quyidagi usullarda scale qilish mumkin:

1. **Database**: PostgreSQL replication va sharding
2. **Bot instances**: Webhook + load balancer bilan bir nechta bot instance
3. **Caching**: Redis qo'shish tez-tez so'raladigan ma'lumotlar uchun
4. **Queue**: Celery qo'shish og'ir vazifalar uchun

## 🧪 Testing

`tests/e2e_test.py` botni haqiqiy PostgreSQL bilan, Telegram API'ni esa soxta
session bilan ishga tushirib, barcha asosiy oqimlarni tekshiradi (batafsil:
`TESTING.md`).

## 📊 Monitoring va Logging

Xatolar `logging` orqali yoziladi va foydalanuvchiga umumiy xato xabari
yuboriladi. Production uchun qo'shish mumkin: Sentry, Prometheus + Grafana.
