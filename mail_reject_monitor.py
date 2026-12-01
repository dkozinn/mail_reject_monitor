#!/usr/bin/env python3
"""Watch a Postfix mail log for rejected mail and notify via Apprise.

Rules:
  * at most 1 notification per MIN_INTERVAL seconds (rejections in between are
    batched into the next notification, not dropped)
  * if MAX_NOTIFICATIONS notifications go out within WINDOW seconds, send one
    final "monitoring stopped" alert and exit

Config (environment):
  APPRISE_CONFIG  path to your Apprise config file (text or YAML)
                  (default: ~/.config/apprise)
  APPRISE_TAG     optional tag(s) selecting which services to notify;
                  comma = OR, space = AND. Unset notifies every service.
  MAIL_LOG        log path (default /var/log/mail.log)
"""
import os
import re
import socket
import sys
import time
from collections import deque

import apprise

LOG_PATH = os.environ.get("MAIL_LOG", "/var/log/mail.log")
APPRISE_CONFIG = os.environ.get(
    "APPRISE_CONFIG", os.path.expanduser("~/.config/apprise"))
APPRISE_TAG = os.environ.get("APPRISE_TAG") or None

MIN_INTERVAL = 60        # seconds between notifications
MAX_NOTIFICATIONS = 10   # stop when this many notifications...
WINDOW = 600             # ...have been sent within this many seconds
MAX_LINES_IN_BODY = 5    # sample log lines included in each notification

# Inbound refusals: "NOQUEUE: reject: RCPT from ..." / "<queueid>: reject: header ..."
# Outbound failures: "... status=bounced (host x said: 550 ...)"
# The \b before "reject:" stops it matching text like "Recipient address rejected:".
REJECT_RE = re.compile(r"\breject:|\bstatus=bounced\b")


def follow(path):
    """Yield each new line from `path`, like `tail -F`.

    Yields None about once a second while idle, so the caller can do timed
    work (flushing batched alerts) even when the log is quiet.
    """
    f = None
    first_open = True
    while True:
        if f is None:
            try:
                f = open(path, "rb")
            except FileNotFoundError:
                first_open = False  # when it appears later, read from the top
                yield None
                time.sleep(1)
                continue
            if first_open:
                f.seek(0, os.SEEK_END)  # skip history, only watch new lines
            first_open = False

        line = f.readline()
        if line.endswith(b"\n"):
            yield line.decode(errors="replace").rstrip("\n")
            continue
        if line:
            # Writer is mid-line; rewind and wait for the rest of it.
            f.seek(-len(line), os.SEEK_CUR)

        # Idle: detect rotation (new inode) or truncation (file shrank).
        try:
            st = os.stat(path)
            if st.st_ino != os.fstat(f.fileno()).st_ino or st.st_size < f.tell():
                f.close()
                f = None
                continue
        except FileNotFoundError:
            pass  # mid-rotation; keep the old handle until the new file exists

        yield None
        time.sleep(1)


def main():

    config = apprise.AppriseConfig()
    if not config.add(APPRISE_CONFIG):
        sys.exit("Could not load APPRISE_CONFIG.")

    notifier = apprise.Apprise()
    notifier.add(config)

    # Fail now on a mistyped tag instead of silently never alerting.
    matches = notifier.find(tag=APPRISE_TAG) if APPRISE_TAG else notifier.find()
    if not list(matches):
        sys.exit("No Apprise services match that tag.")

    host = socket.gethostname()
    count = 0                              # rejections not yet reported
    recent = deque(maxlen=MAX_LINES_IN_BODY)
    last_sent = float("-inf")              # first rejection alerts immediately
    sent_times = deque()                   # when recent notifications went out

    for line in follow(LOG_PATH):
        if line and REJECT_RE.search(line):
            count += 1
            recent.append(line[:300])

        now = time.monotonic()
        if count and now - last_sent >= MIN_INTERVAL:
            body = f"{count} rejection(s) since last alert:\n" + "\n".join(recent)
            if not notifier.notify(title=f"Mail rejected on {host}", body=body,
                                   tag=APPRISE_TAG):
                print("Apprise notification failed", file=sys.stderr)
            last_sent = now
            count = 0
            recent.clear()

            sent_times.append(now)
            while sent_times and now - sent_times[0] > WINDOW:
                sent_times.popleft()

            if len(sent_times) >= MAX_NOTIFICATIONS:
                notifier.notify(
                    title=f"Mail reject monitor STOPPED on {host}",
                    body=(f"{MAX_NOTIFICATIONS} notifications in "
                          f"{WINDOW // 60} minutes. Monitoring has exited; "
                          "restart it manually after investigating."),
                    tag=APPRISE_TAG,
                )
                sys.exit(2)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
