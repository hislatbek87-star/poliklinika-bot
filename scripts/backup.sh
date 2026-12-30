#!/bin/sh
# Har kuni bazadan nusxa oladi, 14 kundan eski nusxalarni o'chiradi.
# Tugallanmagan nusxa .part nomi bilan qoladi va keyingi urinishda ustidan yoziladi.
set -u
umask 077
# Birinchi yonishda bot jadvallarni yaratguncha kutadi, aks holda birinchi nusxa bo'sh chiqadi.
until [ "$(psql -Atc "select to_regclass('public.users') is not null" 2>/dev/null)" = t ]; do sleep 5; done
while true; do
  file="/backups/bot-$(date +%Y%m%d-%H%M%S).dump"
  if pg_dump --format=custom --file=/backups/current.part; then
    mv /backups/current.part "$file"
    echo "backup: $file"
    find /backups -name 'bot-*.dump' -mtime +14 -delete
    sleep 86400
  else
    echo "backup FAILED, 10 daqiqadan keyin qayta uriniladi" >&2
    sleep 600
  fi
done
