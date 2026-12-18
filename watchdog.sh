#!/bin/bash
# Restart Telegram poller if it died (e.g. VM restart). Run by cron every 5 min.
# Match any python running poll_bot.py, whatever the venv/script path.
# The bracket trick ([p]oll) keeps this pgrep from matching its own
# command line; a plain "poll_bot.py" in the pattern would self-match.
# The "$" anchor is load-bearing: it matches only a cmdline ENDING in
# poll_bot.py, i.e. the real python process. Without it, a parent shell
# whose command line merely CONTAINS the pattern text (e.g. a watchdog
# run invoked from an exec command that also ran a literal pgrep check)
# matches, and the watchdog wrongly thinks the poller is alive.
# (2026-11-25 23:43 WIB: exactly that happened — VM had restarted,
# poller was dead, watchdog exited 0 without restarting because the
# calling exec's cmdline contained "python.*poll_bot.py".)
# (2026-11-25: an older duplicate started as ".venv/bin/python
# /home/.../poll_bot.py" did NOT match the old venv-path pattern, so the
# watchdog spawned a second poller and both got HTTP 409 from Telegram.)
if ! pgrep -f "[p]oll_bot\.py$" > /dev/null 2>&1; then
  cd ~/workspace/custom-connectors/custom.telegram/bin || exit 1
  setsid nohup env BIG_MONEY_TELEGRAM=1 ~/workspace/trading-bot/.venv/bin/python poll_bot.py >> poll_bot.log 2>&1 < /dev/null &
  sleep 5
  # Retry once if the first launch did not survive (seen after VM restarts)
  if ! pgrep -f "[p]oll_bot\.py$" > /dev/null 2>&1; then
    setsid nohup env BIG_MONEY_TELEGRAM=1 ~/workspace/trading-bot/.venv/bin/python poll_bot.py >> poll_bot.log 2>&1 < /dev/null &
  fi
fi
