#!/usr/bin/env bash
# -*- coding: utf-8 -*-
# update_safe.sh — تحديث آمن للبوت: نسخة احتياطية تلقائية قبل أي حاجة + رجوع بسرعة.
#
# طريقة الاستخدام على سيرفر Altare (من مجلد البوت):
#   ./update_safe.sh backup          # نسخة احتياطية كاملة (قاعدة + كود + إعدادات) قبل التحديث
#   ./update_safe.sh deploy NEW.zip  # يفك الملف الجديد بعد ما ياخد نسخة، ويحافظ على bot_config.json والقاعدة
#   ./update_safe.sh rollback        # يرجع آخر نسخة احتياطية لو حصلت مشكلة
#   ./update_safe.sh list            # يعرض النسخ الاحتياطية الموجودة
#
# ملاحظات:
# - البوت لازم يكون واقف قبل deploy/rollback.
# - النسخ بتتحفظ في مجلد backups/ جنب البوت، ومفيش حاجة تتتمسح غير بإيدك.
# - زي أي تحديث: جرّب الأول على نسخة تجربة لو عندك.
# - TARGET (اختياري): مجلد البوت لو بتشغل السكريبت من مكان تاني
#   (مثال: bash update_safe.sh deploy new.zip /home/user/bot). الافتراضي: مجلد السكريبت.
set -euo pipefail

APP_DIR="$(cd "${TARGET:-$(dirname "$0")}" && pwd)"
cd "$APP_DIR"
BK="backups"; STAMP="$(date +%Y%m%d_%H%M%S)"
KEEP_CFG="bot_config.json"          # الملفات اللي بتتفضل زي ما هي عند التحديث
KEEP_DB=$(ls bot_data.db* 2>/dev/null || true)

say(){ printf '%s\n' "$*"; }
die(){ printf '❌ %s\n' "$*" >&2; exit 1; }

do_backup(){
  mkdir -p "$BK"
  DST="$BK/pre_update_$STAMP"; mkdir -p "$DST"
  # نسخة القاعدة بنقطة سكون (WAL checkpoint) عشان تطلع سليمة والبوت واقف
  if [ -f bot_data.db ]; then
    python3 - <<'PY' || die "القاعدة مفتوحة/مش متحققة — وقّف البوت الأول"
import sqlite3
c = sqlite3.connect("bot_data.db")
r = c.execute("PRAGMA integrity_check").fetchone()[0]
c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
c.close()
print("integrity:", r)
assert r == "ok"
PY
  fi
  cp -a bot_data.db* "$DST/" 2>/dev/null || true
  cp -a "$KEEP_CFG" "$DST/" 2>/dev/null || true
  cp -a bot_audit.log* "$DST/" 2>/dev/null || true
  # كود اللحظة (بدون pycache) عشان الرجوع يرجّع نفس النسخة بالظبط
  tar --exclude='__pycache__' --exclude='backups' -cf "$DST/code.tar" -- *.py web requirements.txt 2>/dev/null || true
  say "✅ نسخة احتياطية اتعملت: $DST ($(du -sh "$DST" | cut -f1))"
  echo "$DST" > "$BK/LATEST"
}

case "${1:-}" in
  backup)
    do_backup ;;
  deploy)
    NEWZIP="$(readlink -f "${2:-}")"
    [ -f "$NEWZIP" ] || die "استخدام: ./update_safe.sh deploy ملف_النسخة.zip"
    [ -d backups ] || do_backup          # مفيش نسخة قبل التحديث = اعمل واحدة دلوقتي
    do_backup                            # نسخة مخصوصة للتحديث ده
    rm -rf __pycache__ || true
    rm -rf /tmp/bm_new && mkdir -p /tmp/bm_new
    python3 -c "import zipfile,sys; zipfile.ZipFile(sys.argv[1]).extractall('/tmp/bm_new')" "$NEWZIP" || die "فك الملف فشل"
    [ -d /tmp/bm_new/bot ] || die "الـ zip مفيهوش مجلد bot/"
    # شيل الكود القديم (غير المحفوظ) وحط الجديد
    find . -maxdepth 1 -name '*.py' ! -name 'update_safe.sh' -delete
    cp -a /tmp/bm_new/bot/*.py .
    rm -rf web_new; mkdir -p web; cp -a /tmp/bm_new/bot/web/* web/ 2>/dev/null || true
    cp -a /tmp/bm_new/bot/requirements.txt . 2>/dev/null || true
    pip install -q -r requirements.txt 2>/dev/null || say "⚠️ حدّث المكتبات بإيدك: pip install -r requirements.txt"
    rm -rf /tmp/bm_new
    say "✅ الكود اتحدث. القاعدة والإعدادات محفوظين زي ما هما."
    say "   لو القاعدة قديمة، البوت يترقّيها لوحده أول تشغيل (إضافات بس)."
    say "   شغّل البوت وشوف اللوج أول مرة قبل ما تعتمد." ;;
  rollback)
    [ -f "$BK/LATEST" ] || die "مفيش نسخة احتياطية متسجلة"
    SRC="$(cat "$BK/LATEST")"; [ -d "$SRC" ] || die "النسخة $SRC مش موجودة"
    say "الرجوع لـ: $SRC"
    rm -f bot_data.db*; cp -a "$SRC"/bot_data.db* . 2>/dev/null || true
    cp -a "$SRC"/"$KEEP_CFG" . 2>/dev/null || true
    find . -maxdepth 1 -name '*.py' -delete
    tar -xf "$SRC/code.tar" -C .
    say "✅ اتردّت النسخة القديمة (كود + قاعدة + إعدادات). شغّل البوت عادي." ;;
  list)
    ls -1 "$BK"/pre_update_* 2>/dev/null || say "مفيش نسخ" ;;
  *) say "استخدام: $0 {backup|deploy ملف.zip|rollback|list}"; exit 2 ;;
esac
