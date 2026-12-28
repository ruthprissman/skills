#!/bin/bash
# בדיקת המחשב לפני קליפ ב-Blender, למק. רק קורא נתונים. לא מתקין, לא משנה ולא שולח כלום.
# נכתב לפי התיעוד, ולא נבדק על מק אמיתי.
echo "המחשב: $(sysctl -n hw.model), macOS $(sw_vers -productVersion)"
echo "מעבד: $(sysctl -n machdep.cpu.brand_string)"
echo "זיכרון: $(( $(sysctl -n hw.memsize) / 1073741824 ))GB"
echo "מקום פנוי: $(df -g "$HOME" | awk 'NR==2{print $4}')GB"
system_profiler SPDisplaysDataType | grep -E "Chipset Model|Total Number of Cores|VRAM" | sed 's/^ */כרטיס מסך: /'
[ "$(uname -m)" = "arm64" ] || echo "- מק עם מעבד Intel: Blender 5 לא מיועד לו. לבדוק ב-blender.org לפני שממשיכים."
found=""
for b in /Applications/Blender*.app "$HOME"/Applications/Blender*.app; do
  [ -d "$b" ] || continue; found=1
  echo "Blender: $b"
  echo "PYTHON=$(ls "$b"/Contents/Resources/*/python/bin/python3* 2>/dev/null | grep -v config | head -1)"
done
[ -n "$found" ] || echo "Blender: לא מותקן"
if command -v codex >/dev/null; then
  if codex login status >/dev/null 2>&1; then echo "Codex: מותקן ומחובר"; else echo "Codex: מותקן, לא מחובר"; fi
else echo "Codex: לא מותקן (לא חובה)"; fi
