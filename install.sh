#!/bin/bash
sudo install -m 755 mail_reject_monitor.py /usr/local/bin/
sudo install -m 644 mail-reject-monitor.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now mail-reject-monitor
systemctl status mail-reject-monitor
echo Test using "logger -p mail.info -t 'postfix/smtpd[1]' 'NOQUEUE: reject: RCPT from test: 554 test'"
journalctl -u mail-reject-monitor -f
