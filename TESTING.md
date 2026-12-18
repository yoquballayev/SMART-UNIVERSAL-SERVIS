# Testing Guide

## Manual Testing Checklist

### 1. Foydalanuvchi flow

#### Buyurtma berish jarayoni

- [ ] Botni ishga tushirish `/start`
- [ ] "Buyurtma berish" tugmasini bosish
- [ ] Xizmat tanlash (masalan: Konditsioner)
- [ ] Xizmat turini tanlash (masalan: Ustanovka)
- [ ] Lokatsiya yuborish (GPS yoki matn; 5 belgidan qisqa manzil rad etiladi)
- [ ] Telefon raqam yuborish (o'z kontakti yoki +998XXXXXXXXX matn)
- [ ] Boshqa odamning kontakti rad etilishi
- [ ] Noto'g'ri telefon matnida xato xabari chiqishi
- [ ] Buyurtmani tasdiqlash ("Tasdiqlash" ni tez ikki marta bosish - bitta buyurtma)
- [ ] Usta haqida ma'lumot olish
- [ ] Ikkinchi buyurtmada saqlangan raqam tugma sifatida taklif qilinishi

#### Orqaga qaytish

- [ ] Ish turidan xizmatlarga qaytish (inline "Orqaga")
- [ ] Lokatsiya bosqichidan ish turiga qaytish
- [ ] Telefon bosqichidan lokatsiyaga qaytish
- [ ] Har qanday bosqichda "Bekor qilish" yoki `/cancel`

#### Mening buyurtmalarim

- [ ] "Mening buyurtmalarim" - oxirgi 10 ta buyurtma va holati
- [ ] Ochiq buyurtmani bekor qilish (tasdiqlash so'raladi)
- [ ] Bo'sh ro'yxat uchun xabar

### 2. Usta flow

- [ ] Usta `/usta` yuborib, o'z raqamini tasdiqlaydi -> "bog'landingiz"
- [ ] Ro'yxatda yo'q raqam -> "topilmadi"
- [ ] Admin username kiritgan usta `/start` bosganda avtomatik bog'lanadi
- [ ] Yangi buyurtmada "Qabul qilish" / "Rad etish" tugmalari keladi
- [ ] "Qabul qilish" -> mijozga xabar, "Bajarildi" tugmasi chiqadi
- [ ] "Rad etish" -> buyurtma boshqa ustaga o'tadi, mijoz xabardor qilinadi
- [ ] Hech kim qolmasa buyurtma "Kutilmoqda" bo'ladi, adminlarga xabar boradi
- [ ] Boshqa ustaning buyurtmasidagi tugmani bosib bo'lmaydi

### 3. Admin flow

#### Admin paneliga kirish

- [ ] `/admin` komandasi (admin ID bilan)
- [ ] `/admin` komandasi (admin bo'lmagan ID bilan - rad etilishi kerak)

#### Usta qo'shish

- [ ] "Usta qo'shish" tugmasini bosish
- [ ] Ism, familiya kiritish (matn bo'lmagan xabar rad etiladi)
- [ ] Username kiritish yoki "O'tkazib yuborish" / `/skip`
- [ ] Telefon raqam (noto'g'ri format va mavjud usta raqami rad etiladi)
- [ ] Xizmatlarni belgilash (hech biri tanlanmasa ogohlantirish)
- [ ] Usta yaratilganini tasdiqlash

#### Usta o'chirish / tiklash

- [ ] "Usta o'chirish" - faqat faol ustalar ko'rsatiladi
- [ ] Tasdiqlash so'raladi, ochiq buyurtmalar soni ko'rsatiladi
- [ ] O'chirilgan usta yangi buyurtma olmaydi
- [ ] "Ustani tiklash" orqali qayta faollashtirish

#### Ro'yxatlar

- [ ] "Ustalar ro'yxati" - holat, Telegram bog'langanmi, xizmatlar, sahifalash
- [ ] "Buyurtmalar" - holat, mijoz, usta, sahifalash

### 4. Database Testing

#### PostgreSQL orqali

```sql
-- Userlar mavjudligini tekshirish
SELECT * FROM users;

-- Buyurtmalar mavjudligini tekshirish
SELECT * FROM orders;

-- Ustalar va ularning xizmatlari
SELECT m.*, ms.service_id 
FROM masters m 
LEFT JOIN master_services ms ON m.id = ms.master_id;

-- Service va service_types
SELECT s.name, st.name 
FROM services s 
JOIN service_types st ON s.id = st.service_id;
```

### 5. Error Handling

#### Network errors

- [ ] Internet o'chirilgan holda xabar yuborish
- [ ] Database ulanishi yo'q holda operatsiya bajarish
- [ ] Telegram API timeout

#### Validation errors

- [ ] Bo'sh telefon raqam
- [ ] Noto'g'ri formatdagi telefon
- [ ] Mavjud bo'lmagan xizmat ID
- [ ] Bo'sh input fieldlar

#### User errors

- [ ] Noto'g'ri komanda yuborish
- [ ] Noto'g'ri callback data
- [ ] Noto'g'ri state'da xabar yuborish

### 6. Performance Testing

- [ ] 10 ta parallel buyurtma
- [ ] 50 ta parallel buyurtma
- [ ] 100 ta parallel buyurtma
- [ ] Database query tezligi
- [ ] Bot javob berish tezligi

### 7. Security Testing

- [ ] Admin funksiyalariga oddiy user kirisha olmasligini tekshirish
- [ ] SQL injection urinishi
- [ ] XSS urinishi (agar HTML ishlatilsa)
- [ ] Environment variables maxfiyligini tekshirish

## Automated Testing

`tests/e2e_test.py` botni haqiqiy PostgreSQL bilan ishga tushiradi, Telegram
API o'rniga esa so'rovlarni yozib oluvchi soxta session ishlatadi. U mijoz,
usta va admin oqimlarini (50+ tekshiruv) uchidan-uchigacha sinaydi.

**Diqqat:** test jadvallarni `TRUNCATE` qiladi - faqat alohida test bazasida
ishga tushiring.

```bash
psql -U postgres -c "CREATE DATABASE home_services_bot_test;"
psql -U postgres -d home_services_bot_test -f schema.sql
```

```bash
TEST_DB_NAME=home_services_bot_test TEST_DB_PASSWORD=your_password python tests/e2e_test.py
```

Windows PowerShell:

```powershell
$env:TEST_DB_NAME="home_services_bot_test"; $env:TEST_DB_PASSWORD="your_password"; python tests\e2e_test.py
```

Sozlamalar: `TEST_DB_HOST` (localhost), `TEST_DB_PORT` (5432),
`TEST_DB_NAME`, `TEST_DB_USER` (postgres), `TEST_DB_PASSWORD`.
Oxirida `FAILS: none` chiqsa, hammasi o'tdi.

## Regression Testing

Before each release:

1. [ ] Run full manual test checklist
2. [ ] Run all automated tests
3. [ ] Check database integrity
4. [ ] Verify all error messages
5. [ ] Test with different user permissions
6. [ ] Test edge cases

## Bug Reporting Template

```markdown
**Bug Title**: Clear, descriptive title

**Environment**:
- OS: Ubuntu 22.04
- Python: 3.11
- Database: PostgreSQL 14

**Steps to Reproduce**:
1. Start bot
2. Send /start
3. Click "Buyurtma berish"
4. ...

**Expected Behavior**:
User should see service selection

**Actual Behavior**:
Error message appears

**Screenshots**:
[Attach if applicable]

**Logs**:
```
[Paste relevant logs]
```

**Priority**: High/Medium/Low
```

## Performance Benchmarks

Target metrics:

- Response time: < 1 second
- Database query time: < 100ms
- Maximum concurrent users: 1000+
- Uptime: 99.9%

## CI/CD Testing

```yaml
# .github/workflows/test.yml
name: Tests

on: [push, pull_request]

jobs:
  test:
    runs-on: ubuntu-latest

    services:
      postgres:
        image: postgres:16
        env:
          POSTGRES_DB: test_db
          POSTGRES_PASSWORD: test_pass
        ports:
          - 5432:5432
        options: >-
          --health-cmd pg_isready
          --health-interval 10s

    steps:
      - uses: actions/checkout@v4

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: '3.12'

      - name: Install dependencies
        run: pip install -r requirements.txt

      - name: Apply schema
        run: psql -h localhost -U postgres -d test_db -f schema.sql
        env:
          PGPASSWORD: test_pass

      - name: Run tests
        run: python tests/e2e_test.py
        env:
          TEST_DB_NAME: test_db
          TEST_DB_PASSWORD: test_pass
```
