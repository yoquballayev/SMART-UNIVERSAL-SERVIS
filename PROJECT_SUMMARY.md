# 📊 Loyiha Haqida To'liq Ma'lumot

## 🎯 Loyiha Maqsadi

Telegram bot orqali uy xizmatlarini (konditsioner, elektrika, santexnika, qurilish) buyurtma qilish va avtomatik ravishda mos ustalarga topshirish tizimi.

## ✨ Asosiy Xususiyatlar

### Foydalanuvchi uchun:
- ✅ 4 xil xizmat (Konditsioner, Elektrika, Santexnika, Qurilish)
- ✅ Har bir xizmat uchun turli ish turlari (11 ta)
- ✅ Lokatsiya yuborish (GPS yoki matn)
- ✅ Telefon raqam yuborish (kontakt yoki matn), saqlangan raqamni qayta taklif qilish
- ✅ Har bir bosqichda "Orqaga" va "Bekor qilish"
- ✅ Buyurtmani tasdiqlash va biriktirilgan usta kontaktlari
- ✅ Buyurtma holati o'zgarganda xabar (qabul qilindi, boshqa usta, bajarildi)
- ✅ O'z buyurtmalarini ko'rish va ochiq buyurtmani bekor qilish

### Usta uchun:
- ✅ `/usta` orqali Telegram akkauntini bog'lash (yoki username bo'yicha avtomatik)
- ✅ Yangi buyurtma xabari: mijoz, telefon, xizmat, manzil, lokatsiya
- ✅ "Qabul qilish" / "Rad etish" / "Bajarildi" tugmalari
- ✅ Rad etilgan buyurtma avtomatik keyingi bo'sh ustaga o'tadi

### Admin uchun:
- ✅ Ustalarni qo'shish (xizmatlarni belgilash bilan), o'chirish va tiklash
- ✅ Ustalar ro'yxati (Telegram bog'langanmi, xizmatlari) - sahifalab
- ✅ Buyurtmalar ro'yxati - sahifalab
- ✅ Yangi buyurtma, usta topilmagan va bekor qilingan buyurtmalar haqida xabar

## 🏗 Texnologiyalar

| Texnologiya | Versiya | Maqsad |
|-------------|---------|--------|
| Python | 3.11-3.14 | Asosiy dasturlash tili |
| aiogram | 3.34 | Telegram Bot framework |
| PostgreSQL | 14+ | Database |
| asyncpg | 0.32 | Async PostgreSQL driver |
| pydantic-settings | 2.16 | Sozlamalar |
| Redis | ixtiyoriy | FSM holatlarini saqlash |

## 📂 Fayl Tuzilishi

```
SMART-UNIVERSAL-SERVIS/
├── main.py              # Butun bot (settings, db, repository, service, handler)
├── schema.sql           # Database sxemasi (idempotent, eski bazani yangilaydi)
├── requirements.txt     # Dependencies
├── .env.example         # Sozlamalar namunasi
├── tests/
│   └── e2e_test.py      # Uchidan-uchigacha test (haqiqiy PostgreSQL)
├── README.md            # Asosiy dokumentatsiya
├── QUICKSTART.md        # Tezkor boshlash
├── ARCHITECTURE.md      # Arxitektura
├── API.md               # Kod API
└── TESTING.md           # Test qilish
```

## 🗄 Database Sxemasi

1. **users** - telegram_id, username, first_name, phone_number
2. **services** - Konditsioner, Elektrika, Santexnika, Qurilish
3. **service_types** - Ustanovka, Remont, Montaj va h.k.
4. **masters** - ism, familiya, telefon, telegram_username, telegram_id, is_active
5. **master_services** - usta ↔ xizmat (many-to-many)
6. **orders** - mijoz, usta, xizmat, ish turi, manzil/lokatsiya, telefon, status
7. **order_rejections** - buyurtmani rad etgan ustalar

## 🔄 User Flow

```
/start → "Buyurtma berish"
    ↓
Xizmat → Ish turi → Manzil (lokatsiya/matn) → Telefon → Tasdiqlash
    ↓
Eng kam band faol usta biriktiriladi → ustaga, mijozga va adminlarga xabar
    ↓
Usta: Qabul qilish → Bajarildi   (yoki Rad etish → keyingi usta)
```

## 🔒 Xavfsizlik

- ✅ Admin middleware (faqat `ADMIN_IDS`)
- ✅ SQL injection himoyasi (parameterized queries)
- ✅ Maxfiy ma'lumotlar `.env` da
- ✅ Input validation (telefon, manzil, ism, username)
- ✅ Usta/mijoz faqat o'z buyurtmasini o'zgartira oladi (atomar holat o'zgarishi)
- ✅ Faqat o'z kontaktini yuborish mumkin

## 🎯 Holat

✅ **Tayyor:**
- Umumiy error handler va logging
- Tranzaksiyalar (usta yaratish, buyurtma yaratish, rad etishda qayta biriktirish)
- Ikki marta "Tasdiqlash" bosilganda bitta buyurtma
- Telegram 4096 belgi limiti uchun sahifalash

❌ **Kelajakda qo'shish mumkin:**
- Admin tomonidan buyurtmani qo'lda ustaga biriktirish
- Ustani tahrirlash
- To'lov va reyting tizimi
- Ustalarning ish jadvali
- Ko'p tillilik

## 🛠 Maintenance

- Database backup (kunlik)
- Dependencies yangilash (oylik)
- `schema.sql` ni yangi versiyadan keyin qayta ishga tushirish
