#!/usr/bin/env python3
"""Start HW Lifecycle Tracker on any OS (Windows, macOS, Linux, Raspberry Pi).

    python run.py                 # serve on port 5000 for every device on your network
    python run.py --seed          # first run with demo data
    python run.py --port 8080 --open

It also runs the scheduled checks (courier tracking, alerts, reminders, mailbox) in the background,
so no cron / Task Scheduler setup is needed. Uses Waitress (production server, works on Windows)
when installed, otherwise Flask's built-in server.
"""
import argparse
import os
import socket
import sys
import threading
import time
import webbrowser

from app import create_app


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no packet is sent; just picks the LAN interface
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def scheduler(app, minutes):
    from app.services import jobs

    while True:
        time.sleep(minutes * 60)
        try:
            with app.app_context():
                jobs.run_all()
        except Exception as exc:  # keep the web app alive whatever happens in a job
            print(f"[jobs] {exc}", file=sys.stderr)


def main():
    p = argparse.ArgumentParser(description="HW Lifecycle Tracker")
    p.add_argument("--host", default=os.environ.get("HOST", "0.0.0.0"))
    p.add_argument("--port", type=int, default=int(os.environ.get("PORT", 5000)))
    p.add_argument("--seed", action="store_true", help="load demo data if the database is empty")
    p.add_argument("--my-number", default=os.environ.get("DEMO_MY_NUMBER", ""),
                   help="with --seed: your own mobile becomes demo customer Sagar's number and the owner's alert "
                        "number, so the WhatsApp / Telegram tests reach your phone (e.g. 8105977226)")
    p.add_argument("--open", action="store_true", help="open the browser")
    p.add_argument("--jobs-every", type=int, default=int(os.environ.get("JOBS_EVERY_MINUTES", 15)),
                   help="minutes between scheduled checks (0 = off, use cron instead)")
    p.add_argument("--backup", action="store_true", help="make a backup now and exit")
    p.add_argument("--restore", metavar="FILE", help="restore a backup (.db.gz) and exit - stop the running app first")
    p.add_argument("--check", action="store_true", help="run the self-check, print it and exit")
    p.add_argument("--set-password", nargs=2, metavar=("LOGIN", "PASSWORD"),
                   help="set a login's password (creates an owner login if it does not exist) and exit")
    a = p.parse_args()

    app = create_app()
    if a.set_password:
        from app.db import commit
        from app.services import users

        with app.app_context():
            users.reset_login(*a.set_password)
            commit()
        print(f"Password set for '{a.set_password[0]}'. Log in with it now (restart the app if it is running).")
        return
    if a.backup or a.restore or a.check:
        from app.services import backup, system

        with app.app_context():
            if a.backup:
                print("Backup saved:", backup.backup_dir() / backup.make_backup("command line"))
            elif a.restore:
                safety = backup.restore(a.restore)
                print(f"Restored {a.restore}. Your previous data was saved as {safety}.")
            else:
                for name, level, detail in system.checks():
                    print(f"  [{level.upper():4}] {name}: {detail}")
        return
    if a.seed:
        from app.seed import seed

        with app.app_context():
            seed(my_number=a.my_number or None)
    if a.jobs_every > 0:
        threading.Thread(target=scheduler, args=(app, a.jobs_every), daemon=True).start()

    local = f"http://127.0.0.1:{a.port}"
    print(f"\n  HW Lifecycle Tracker v{app.config['VERSION']} running.\n  On this computer:      {local}\n"
          f"  Phones / other PCs:    http://{lan_ip()}:{a.port}\n  Data folder:           {app.instance_path}\n")
    if a.open or getattr(sys, "frozen", False):
        threading.Timer(1.5, lambda: webbrowser.open(local)).start()
    try:
        from waitress import serve

        serve(app, host=a.host, port=a.port, threads=8)
    except ImportError:
        app.run(host=a.host, port=a.port, threaded=True)


if __name__ == "__main__":
    main()
