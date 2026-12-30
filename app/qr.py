"""Botga olib boradigan QR-kod: python -m app.qr op15_qabul_bot → qr.png"""

import re
import sys

import qrcode


def main() -> None:
    username = (sys.argv[1] if len(sys.argv) == 2 else "").removeprefix("@")
    if not re.fullmatch(r"[A-Za-z]\w{4,31}", username):
        sys.exit("Bot nomini yozing: python -m app.qr op15_qabul_bot")
    qrcode.make(f"https://t.me/{username}", box_size=20, border=4).save("qr.png")
    print(f"qr.png tayyor: https://t.me/{username}")


if __name__ == "__main__":
    main()
