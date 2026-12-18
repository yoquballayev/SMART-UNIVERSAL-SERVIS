# Telegram Bot - SMART-UNIVERSAL-SERVIS

Uy xizmatlari (konditsioner, elektrika, santexnika, qurilish) uchun buyurtma
qabul qiluvchi va ularni ustalarga taqsimlovchi Telegram bot.

## Stack
- Python 3.11+
- aiogram 3
- PostgreSQL 14+
- Redis (ixtiyoriy, FSM holatlarini saqlash uchun)

## Tuzilma
- `main.py` - butun bot: settings, database, repository'lar, biznes logika, handler'lar
- `schema.sql` - database sxemasi (idempotent, eski bazani ham yangilaydi)
- `tests/e2e_test.py` - haqiqiy PostgreSQL bilan uchidan-uchigacha test
- `.env.example` - sozlamalar namunasi

## Qanday ishlaydi
1. Mijoz xizmat, ish turi, manzil (lokatsiya yoki matn) va telefonni yuboradi.
2. Bot buyurtmani shu xizmatni ko'rsatadigan eng kam band faol ustaga biriktiradi.
3. Usta Telegram'da buyurtmani oladi va "Qabul qilish" / "Rad etish" / "Bajarildi"
   tugmalari bilan javob beradi. Rad etilsa buyurtma boshqa ustaga o'tadi.
4. Mijozga har bir o'zgarish haqida xabar boradi, adminlarga esa yangi va
   usta topilmagan buyurtmalar haqida.
5. Mijoz "Mening buyurtmalarim" bo'limida ochiq buyurtmasini bekor qilishi mumkin.

Buyurtma holatlari: `pending` (usta yo'q) -> `assigned` -> `accepted` -> `done`,
yoki `cancelled`.

### Ustani Telegram'ga bog'lash
Admin ustani qo'shgandan keyin usta buyurtmalarni Telegram'da olishi uchun
akkauntini bog'lashi kerak:
- botga `/usta` yuborib, o'z raqamini ("Raqam yuborish" tugmasi) jo'natadi
  (raqam admin kiritgan raqam bilan bir xil bo'lishi kerak), yoki
- admin username kiritgan bo'lsa, o'sha akkauntdan `/start` bosadi.

Bog'lanmagan ustalar ham biriktirilishi mumkin (mijozga ularning telefoni
beriladi), lekin bog'langan ustalarga ustunlik beriladi. Admin panelidagi
"Ustalar ro'yxati" kim bog'langanini ko'rsatadi.

## Buyruqlar
- `/start` - bosh menyu
- `/cancel` - joriy amalni bekor qilish
- `/usta` - usta sifatida Telegram akkauntini bog'lash
- `/admin` - admin panel (faqat `ADMIN_IDS` dagilar uchun)

## O'rnatish (Windows)
1. Virtual environment:
```powershell
python -m venv venv
venv\Scripts\activate
```

2. Kutubxonalar:
```powershell
pip install -r requirements.txt
```

3. PostgreSQL database:
```sql
CREATE DATABASE home_services_bot;
```

4. Schema import:
```powershell
psql -U postgres -d home_services_bot -f schema.sql
```

5. `.env` fayl (`.env.example` dan nusxa oling):
```env
BOT_TOKEN=your_bot_token
ADMIN_IDS=123456789
DB_HOST=localhost
DB_PORT=5432
DB_NAME=home_services_bot
DB_USER=postgres
DB_PASSWORD=your_password
# REDIS_URL=redis://localhost:6379/0
```
`ADMIN_IDS` ga bir nechta ID ni vergul bilan yozish mumkin.

6. Botni ishga tushirish:
```powershell
python main.py
```

## Yangilash (eski versiyadan)
Bazani yangilash uchun `schema.sql` ni qayta ishga tushiring - u mavjud
ma'lumotlarni saqlagan holda yangi jadval/ustunlarni qo'shadi:
```powershell
psql -U postgres -d home_services_bot -f schema.sql
```
So'ng `pip install -r requirements.txt` bilan kutubxonalarni yangilang.

## Redis (ixtiyoriy)
Odatda FSM holatlari xotirada saqlanadi va bot qayta ishga tushganda yarim
qolgan buyurtmalar yo'qoladi. Buni oldini olish uchun:
```powershell
pip install redis
```
va `.env` ga `REDIS_URL=redis://localhost:6379/0` qo'shing.

## Eslatma
Ushbu versiyada Linuxga xos `.sh` deploy skriptlari olib tashlangan.
