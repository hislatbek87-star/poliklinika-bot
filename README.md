# Oilaviy poliklinika Telegram boti

Bemorlar uchun: qabulga yozilish, o'z shifokorini topish, uyga chaqirish, tahlil natijalari (PDF), emlash va skrining jadvali, murojaat.
Xodimlar uchun (shu botning o'zida): bemorni qabulga yozish, navbat, uyga chaqiruvlar, qabulni yopish, natija yuborish, e'lon, baholar.

## Ishga tushirish

1. **Bot oching.** Telegram'da @BotFather → `/newbot`. Token faqat `.env` faylida turadi. Logotip va ish vaqtini `/setuserpic` va `/setdescription` bilan qo'shing.
2. **`data/clinic.example.yaml` dan `data/clinic.yaml` nusxasini oling va to'ldiring** (xodimlar telefoni bor, shuning uchun git'ga qo'shilmaydi). Namunada: poliklinika, shifokorlar va ish jadvali, xodimlar telefoni, mahalla va ko'chalar.
3. **`.env.example` dan `.env` nusxasini oling**, `BOT_TOKEN` va `POSTGRES_PASSWORD` ni yozing (parol faqat harf va raqamdan).
4. **Serverda:** `docker compose up -d --build`. Jurnal: `docker compose logs -f bot`.

Yangi server uchun (Ubuntu 24.04, 2 yadro, 4 GB xotira yetarli): `sudo apt install docker.io docker-compose-v2`, keyin loyihani `~/poliklinika-bot` ga qo'ying. Kod o'zgargach, serverda yana `docker compose up -d --build`.

Bot Telegram bilan o'zi bog'lanadi (long polling), shuning uchun domen, SSL-sertifikat va ochiq port kerak emas. Bitta token bilan bir vaqtda faqat bitta nusxa ishlasin.

O'z kompyuteringizda sinash (SQLite, Docker'siz):

```
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python -m app.main
```

## Xodimlar

Alohida login yo'q. Xodim botda `clinic.yaml` dagi telefon raqamini tasdiqlasa, rahbarga so'rov boradi. Rahbar «👥 Xodim so'rovlari» da tasdiqlagach, «🗂 Xodimlar menyusi» ochiladi. Botda hali rahbar bo'lmasa, birinchi rahbar darhol kiradi.

| Rol | Imkoniyatlari |
|---|---|
| `admin` | hammasi, e'lon va murojaatlar ham |
| `registrar` | bemorni yozish, barcha navbatlar, chaqiruvlar, natija yuborish, qabulni yopish |
| shifokor | o'z navbati, uyga chaqiruvlar |
| `nurse` | uyga chaqiruvlar |
| `lab` | natija yuborish |

`clinic.yaml` o'zgargach: `docker compose restart bot`. Fayldan olib tashlangan xodimning huquqi ham o'sha paytda yopiladi. `code` qiymatlarini keyin o'zgartirmang: bot shifokorni shu belgi orqali taniydi.

## Bilib qo'ying

- **Navbat bitta bo'lishi uchun** telefon qilgan yoki o'zi kelgan bemorni ham ro'yxatxona botda yozsin: «🗂 Xodimlar menyusi» → «➕ Bemorni yozish». Qog'ozga yozilgan vaqt botda bo'sh ko'rinadi.
- **Botda yo'q bemorga** eslatma va xabar bormaydi: talonni xodim aytadi, qabul bekor bo'lsa, bot xodimga bemorning telefonini ko'rsatadi. Bemor keyin o'sha telefon, ism va tug'ilgan sana bilan ro'yxatdan o'tsa, qabuli kabinetida paydo bo'ladi.
- **Botda yo'q bemorning roziligini** ro'yxatxona o'zi oladi: uning ismi, telefoni va tug'ilgan sanasi bazada saqlanadi.
- **Uyga chaqiruv** botdagi barcha shifokor, hamshira va ro'yxatxonaga boradi, kim birinchi «Qabul qilaman» ni bossa, o'shaniki. Rad etishni faqat ro'yxatxona va rahbar qila oladi.
- **E'lon** boshqa rahbar tasdiqlagach tarqatiladi. Botda bitta rahbar bo'lsa, darhol ketadi.
- **Jurnal** (`audit` jadvali): bemorni qidirish, navbat, qabul va chaqiruvni ochish, natija, e'lon va xodim tasdig'i kim tomonidan, qachon bajarilgani yoziladi.
- **Xizmat hududi** `clinic.yaml` dagi `region`: xaritadagi joylashuv undan tashqarida bo'lsa, qabul qilinmaydi. Bu taxminiy to'rtburchak, qo'lda yozilgan manzil tekshirilmaydi.
- **Baholash so'rovi** xodim «✔️ Qabul tugadi» ni bosganda boradi.
- **Emlash kalendari** Sanitariya-epidemiologik osoyishtalik qo'mitasi [sahifasidan](https://gov.uz/oz/sanepid/news/view/223776) olingan. Skrining davriyligi (yiliga bir marta) taxminiy. Ikkalasini mas'ul shifokor tasdiqlasin.
- **Voyaga yetgan yaqinning tahlili** hisob egasiga ko'rsatilmaydi: u o'z raqami bilan ro'yxatdan o'tadi.

## Shaxsiy ma'lumotlar

- Rozilik so'raladi, `/privacy` va `/delete_me` ishlaydi, natijani kim yuborgani va ochgani `audit` jadvaliga yoziladi.
- Baza shifrlanmaydi: server diskini shifrlang, serverga kirishni cheklang.
- PDF natijalar Telegram serverlarida saqlanadi, bazada faqat fayl belgisi turadi.
- Ishga tushirishdan oldin yurist «Shaxsga doir ma'lumotlar to'g'risida»gi Qonunning amaldagi tahriri bo'yicha server joylashuvi va tibbiy ma'lumotni Telegram orqali uzatishni tasdiqlasin.

## Zaxira nusxa

`backup` xizmati har kuni `backups/` ga nusxa oladi va 14 kun saqlaydi. Nusxalarni boshqa serverga ham ko'chiring. Tiklash:

```
docker compose stop bot
docker compose exec backup pg_restore -d bot --clean --if-exists /backups/bot-SANA.dump
docker compose start bot
```

## Sinov va e'lon

1. `clinic.yaml` ga haqiqiy xodimlarni kiritib, 3–5 kun ular bilan sinang: bir vaqtga ikki kishi yozilishi, raqam yuborish, geolokatsiya, natija yuborish.
2. QR-kod: `python -m app.qr bot_username` → `qr.png`. Kirish eshigi, ro'yxatxona va xonalar eshigiga yopishtiring.

## Dasturchiga

```
.venv\Scripts\python -m pytest                              # SQLite
$env:TEST_DB="postgres"; .venv\Scripts\python -m pytest     # haqiqiy PostgreSQL (o'zi ko'tariladi)
.venv\Scripts\ruff check .
```

Jadvallar birinchi yonishda yaratiladi. Migratsiya vositasi yo'q: `app/models.py` da mavjud jadval o'zgarsa, bazani qo'lda yangilash kerak.
