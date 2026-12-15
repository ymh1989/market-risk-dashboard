#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$ROOT/.env"
EXAMPLE_ENV="$ROOT/.env.example"
LOG_DIR="$ROOT/logs"

if [[ ! -f "$ENV_FILE" ]]; then
  cp "$EXAMPLE_ENV" "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  echo "Created $ENV_FILE. Fill TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID, then run this installer again."
  exit 1
fi

set -a
source "$ENV_FILE"
set +a

LABEL="${NEWS_DIGEST_LABEL:-com.marketlab.news-digest}"
PREPARE_LABEL="${NEWS_DIGEST_PREPARE_LABEL:-${LABEL}.prepare}"
HOUR="${NEWS_DIGEST_HOUR:-8}"
MINUTE="${NEWS_DIGEST_MINUTE:-30}"
TIMES="${NEWS_DIGEST_TIMES:-$(printf "%02d:%02d" "$HOUR" "$MINUTE")}"
PREPARE_MINUTES_BEFORE="${NEWS_DIGEST_PREPARE_MINUTES_BEFORE:-30}"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
PREPARE_PLIST="$HOME/Library/LaunchAgents/$PREPARE_LABEL.plist"
CALENDAR_INTERVALS=""
PREPARE_CALENDAR_INTERVALS=""
UNIQUE_MINUTES=""
UNIQUE_PREPARE_TIMES=""

if [[ ! "$PREPARE_MINUTES_BEFORE" =~ ^[0-9]+$ ]] || (( 10#$PREPARE_MINUTES_BEFORE > 1439 )); then
  echo "Invalid NEWS_DIGEST_PREPARE_MINUTES_BEFORE: $PREPARE_MINUTES_BEFORE" >&2
  exit 1
fi

IFS=',' read -ra schedule_times <<< "$TIMES"
for schedule_time in "${schedule_times[@]}"; do
  schedule_time="${schedule_time//[[:space:]]/}"
  [[ -z "$schedule_time" ]] && continue
  schedule_hour="${schedule_time%%:*}"
  schedule_minute="${schedule_time#*:}"
  if [[ "$schedule_hour" == "$schedule_time" || ! "$schedule_hour" =~ ^[0-9]{1,2}$ || ! "$schedule_minute" =~ ^[0-9]{1,2}$ ]]; then
    echo "Invalid NEWS_DIGEST_TIMES value: $schedule_time" >&2
    exit 1
  fi
  schedule_hour_number=$((10#$schedule_hour))
  schedule_minute_number=$((10#$schedule_minute))
  if (( schedule_hour_number > 23 || schedule_minute_number > 59 )); then
    echo "Invalid NEWS_DIGEST_TIMES value: $schedule_time" >&2
    exit 1
  fi

  if [[ " $UNIQUE_MINUTES " != *" $schedule_minute_number "* ]]; then
    UNIQUE_MINUTES="$UNIQUE_MINUTES $schedule_minute_number"
  fi

  preparation_total=$((
    (schedule_hour_number * 60 + schedule_minute_number - 10#$PREPARE_MINUTES_BEFORE + 1440) % 1440
  ))
  preparation_hour=$((preparation_total / 60))
  preparation_minute=$((preparation_total % 60))
  preparation_key="$preparation_hour:$preparation_minute"
  if [[ " $UNIQUE_PREPARE_TIMES " != *" $preparation_key "* ]]; then
    UNIQUE_PREPARE_TIMES="$UNIQUE_PREPARE_TIMES $preparation_key"
  fi
done

if [[ -z "${UNIQUE_MINUTES// }" ]]; then
  echo "NEWS_DIGEST_TIMES must contain at least one HH:MM value" >&2
  exit 1
fi

for calendar_minute in $UNIQUE_MINUTES; do
  for calendar_hour in $(seq 0 23); do
    CALENDAR_INTERVALS="$CALENDAR_INTERVALS
    <dict>
      <key>Hour</key>
      <integer>$calendar_hour</integer>
      <key>Minute</key>
      <integer>$calendar_minute</integer>
    </dict>"
  done
done

for preparation_time in $UNIQUE_PREPARE_TIMES; do
  preparation_hour="${preparation_time%%:*}"
  preparation_minute="${preparation_time#*:}"
  PREPARE_CALENDAR_INTERVALS="$PREPARE_CALENDAR_INTERVALS
    <dict>
      <key>Hour</key>
      <integer>$preparation_hour</integer>
      <key>Minute</key>
      <integer>$preparation_minute</integer>
    </dict>"
done

mkdir -p "$HOME/Library/LaunchAgents" "$LOG_DIR"

cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/python3</string>
    <string>$ROOT/scripts/send_risk_news_digest.py</string>
    <string>--only-at-scheduled-kst</string>
  </array>
  <key>WorkingDirectory</key>
  <string>$ROOT</string>
  <key>StartCalendarInterval</key>
  <array>$CALENDAR_INTERVALS
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PYTHONUNBUFFERED</key>
    <string>1</string>
  </dict>
  <key>StandardOutPath</key>
  <string>$LOG_DIR/news-digest.log</string>
  <key>StandardErrorPath</key>
  <string>$LOG_DIR/news-digest.err.log</string>
</dict>
</plist>
PLIST

cat > "$PREPARE_PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$PREPARE_LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/python3</string>
    <string>$ROOT/scripts/prepare_risk_news_digest.py</string>
    <string>--only-at-preparation-kst</string>
  </array>
  <key>WorkingDirectory</key>
  <string>$ROOT</string>
  <key>StartCalendarInterval</key>
  <array>$PREPARE_CALENDAR_INTERVALS
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PYTHONUNBUFFERED</key>
    <string>1</string>
  </dict>
  <key>StandardOutPath</key>
  <string>$LOG_DIR/news-digest-prepare.log</string>
  <key>StandardErrorPath</key>
  <string>$LOG_DIR/news-digest-prepare.err.log</string>
</dict>
</plist>
PLIST

launchctl bootout "gui/$(id -u)" "$PLIST" >/dev/null 2>&1 || true
launchctl bootout "gui/$(id -u)" "$PREPARE_PLIST" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
launchctl bootstrap "gui/$(id -u)" "$PREPARE_PLIST"
launchctl enable "gui/$(id -u)/$LABEL"
launchctl enable "gui/$(id -u)/$PREPARE_LABEL"

echo "Installed $LABEL for $TIMES KST using $PLIST"
echo "Installed $PREPARE_LABEL $PREPARE_MINUTES_BEFORE minutes before each batch using $PREPARE_PLIST"
