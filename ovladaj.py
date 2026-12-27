#!/usr/bin/env python3
"""
Betlehem CLI Ovládač (ESP32 + Dual T34 Plugs)
=============================================
Rýchle manuálne ovládanie všetkých komponentov bez nutnosti písať zložité príkazy.
"""

import sys
import os
sys.path.insert(0, os.path.expanduser("~"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import time
import socket
import subprocess
import glob
import betlehem_local as b

def print_help():
    print("""
🎮 BETLEHEM CLI OVLÁDAČ
-----------------------
Použitie:
  ovladaj svetlo on | off | stav
  ovladaj nabijacka on | off | stav
  ovladaj day on | off | stav
  ovladaj senzor [watch]
  ovladaj hlasitost [0-100]
  ovladaj bateria
  ovladaj hudba play | stop
  ovladaj log [pocet_riadkov]
  ovladaj stav
""")

def cmd_svetlo(args):
    action = args[0].lower() if args else "stav"
    b.init_local_devices()
    if action in ["on", "zapnut", "1", "start"]:
        b.set_light(True)
    elif action in ["off", "vypnut", "0", "stop"]:
        b.set_light(False)
    elif action in ["stav", "status", "info"]:
        if b.local_light_plug:
            st = b.local_light_plug.status()
            val = st.get('dps', {}).get('1') if isinstance(st, dict) else None
            stav_str = "ZAPNUTÉ 💡" if val is True else ("VYPNUTÉ ⚪" if val is False else str(st))
            print(f"💡 Svetelná zásuvka (T34): {stav_str} (IP: {b.plug_light_ip})")
        else:
            print("⚠️ Svetelná zásuvka nie je dostupná v sieti.")
    else:
        print("Neznáma akcia pre svetlo. Použite: on | off | stav")

def cmd_nabijacka(args):
    action = args[0].lower() if args else "stav"
    b.init_local_devices()
    if action in ["on", "zapnut", "1", "start"]:
        b.set_charger(True)
    elif action in ["off", "vypnut", "0", "stop"]:
        b.set_charger(False)
    elif action in ["stav", "status", "info"]:
        if b.local_charger_plug:
            st = b.local_charger_plug.status()
            val = st.get('dps', {}).get('1') if isinstance(st, dict) else None
            stav_str = "NABÍJA SA 🔋" if val is True else ("ODPOJENÉ ⚪" if val is False else str(st))
            print(f"🔌 Nabíjacia zásuvka (T34): {stav_str} (IP: {b.plug_charger_ip})")
        else:
            print("⚠️ Nabíjacia zásuvka nie je dostupná v sieti.")
    else:
        print("Neznáma akcia pre nabíjačku. Použite: on | off | stav")

def cmd_day(args):
    action = args[0].lower() if args else "stav"
    b.init_local_devices()
    if action in ["on", "zapnut", "1", "start"]:
        b.set_day_plug(True, allow_in_night=True)
    elif action in ["off", "vypnut", "0", "stop"]:
        b.set_day_plug(False, allow_in_night=True)
    elif action in ["stav", "status", "info"]:
        if b.local_day_plug:
            st = b.local_day_plug.status()
            val = st.get('dps', {}).get('1') if isinstance(st, dict) else None
            stav_str = "ZAPNUTÉ 🕒" if val is True else ("VYPNUTÉ ⚪" if val is False else str(st))
            print(f"🕒 Day Control zásuvka (T34): {stav_str} (IP: {b.plug_day_ip})")
        else:
            print("⚠️ Day Control zásuvka nie je dostupná v sieti.")
    else:
        print("Neznáma akcia pre Day Control. Použite: on | off | stav")

def cmd_log(args):
    lines_count = 30
    if args and args[0].isdigit():
        lines_count = int(args[0])
    files = sorted(glob.glob(os.path.join(b.LOG_DIR, "betlehem_*.log")))
    if not files:
        print(f"📝 Zatiaľ neexistujú žiadne logy v {b.LOG_DIR}")
        return
    latest = files[-1]
    print(f"📝 Posledný log ({os.path.basename(latest)}, celkom {len(files)}/{b.MAX_LOG_FILES}):")
    print("-" * 60)
    try:
        with open(latest, "r", encoding="utf-8") as f:
            lines = f.readlines()
        for line in lines[-lines_count:]:
            print(line, end="")
    except Exception as e:
        print(f"⚠️ Chyba čítania logu: {e}")

def _find_esp32_ip():
    """Nájde IP adresu ESP32-C3 v ARP tabuľke podľa jeho MAC adresy."""
    arp = b.get_arp_table()
    mac = b.ESP32_MAC.lower().replace(":", "").replace("-", "")
    return arp.get(mac)

def cmd_senzor(args):
    mode = args[0].lower() if args else "once"
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.bind(("0.0.0.0", b.UDP_PORT))
    sock.settimeout(3.0)

    # PING pre registráciu IP telefónu u ESP32 a vyžiadanie okamžitého stavu
    esp_ip = _find_esp32_ip()
    try:
        sock.sendto(b"PING", ("255.255.255.255", b.UDP_PORT))
        if esp_ip:
            sock.sendto(b"PING", (esp_ip, b.UDP_PORT))
        if hasattr(b, "last_esp32_ip") and b.last_esp32_ip:
            sock.sendto(b"PING", (b.last_esp32_ip, b.UDP_PORT))
    except Exception:
        pass

    if mode in ["watch", "sledovat", "live", "loop"]:
        print(f"📡 Sledujem UDP správy z ESP32 na porte {b.UDP_PORT} (Ukončíte Ctrl+C)...")
        try:
            last_ping = time.time()
            while True:
                if time.time() - last_ping > 5:
                    last_ping = time.time()
                    try:
                        sock.sendto(b"PING", ("255.255.255.255", b.UDP_PORT))
                    except Exception:
                        pass
                try:
                    data, addr = sock.recvfrom(1024)
                    msg = data.decode("utf-8").strip()
                    if msg == "PING":
                        continue
                    m_txt = "POHYB 👤" if msg == "MOTION:ON" else ("KĽUD 🚶" if msg == "MOTION:OFF" else msg)
                    print(f"\r  ESP32 ({addr[0]}): {m_txt:<20}", end="", flush=True)
                except socket.timeout:
                    pass
        except KeyboardInterrupt:
            print("\nSledovanie ukončené.")
    else:
        print(f"📡 Čakám na správu z ESP32 (port {b.UDP_PORT})...")
        try:
            while True:
                data, addr = sock.recvfrom(1024)
                msg = data.decode("utf-8").strip()
                if msg == "PING":
                    continue
                m_txt = "POHYB DETEKOVANÝ 👤" if msg == "MOTION:ON" else "KĽUD / ŽIADEN POHYB 🚶"
                print(f"✅ Signál z ESP32 ({addr[0]}): {m_txt} ({msg})")
                break
        except socket.timeout:
            print("⚠️ Žiaden UDP paket z ESP32 neprišiel do 3 sekúnd. Overte, či je ESP32 pripojené k WiFi.")
    sock.close()

def cmd_hlasitost(args):
    if not args:
        print("Zadajte percento hlasitosti (0 až 100), napr: ovladaj hlasitost 85")
        return
    try:
        vol = int(args[0])
        vol = max(0, min(100, vol))
        b.apply_phone_volume(vol)
        print(f"🔊 Hlasitosť telefónu nastavená na: {vol}%")
    except ValueError:
        print("Neplatná hodnota. Zadajte číslo od 0 do 100.")

def cmd_bateria():
    pct = b.get_battery_level()
    if pct is not None:
        print(f"🔋 Úroveň batérie telefónu: {pct}%")
    else:
        print("⚠️ Úroveň batérie sa nepodarilo zistiť. Overte nainštalovanú aplikáciu Termux:API.")

def cmd_hudba(args):
    action = args[0].lower() if args else "play"
    if action in ["play", "start", "hraj"]:
        songs = b.find_songs(b.KOLEDY_DIR)
        if not songs:
            print(f"⚠️ Žiadne koledy v {b.KOLEDY_DIR}")
            return
        song = songs[0]
        print(f"🎵 Spúšťam na pozadí: {os.path.basename(song)}")
        subprocess.Popen(["play", "-q", song], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif action in ["stop", "vypnut", "pause"]:
        subprocess.run(["killall", "play"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("🛑 Prehrávanie koledy zastavené.")
    else:
        print("Použite: ovladaj hudba play | stop")

def cmd_stav():
    print("=" * 60)
    print("📊 AKTUÁLNY STAV ZARIADENÍ BETLEHEMU")
    print("=" * 60)
    b.init_local_devices()

    # Svetlo
    if b.local_light_plug:
        st = b.local_light_plug.status()
        val = st.get('dps', {}).get('1') if isinstance(st, dict) else None
        l_txt = "ZAPNUTÉ 💡" if val is True else "VYPNUTÉ ⚪"
    else:
        l_txt = "NEDOSTUPNÉ ⚠️"
    print(f"💡 Svetlo Betlehemu (T34):   {l_txt} (IP: {b.plug_light_ip})")

    # Nabíjačka
    if b.local_charger_plug:
        st = b.local_charger_plug.status()
        val = st.get('dps', {}).get('1') if isinstance(st, dict) else None
        c_txt = "NABÍJA SA 🔋" if val is True else "ODPOJENÉ ⚪"
    else:
        c_txt = "NEDOSTUPNÉ ⚠️"
    print(f"🔌 Nabíjacia zásuvka (T34):  {c_txt} (IP: {b.plug_charger_ip})")

    # Day Control zásuvka
    if b.local_day_plug:
        st = b.local_day_plug.status()
        val = st.get('dps', {}).get('1') if isinstance(st, dict) else None
        d_txt = "ZAPNUTÉ 🕒" if val is True else "VYPNUTÉ ⚪"
    else:
        d_txt = "NEDOSTUPNÉ ⚠️"
    print(f"🕒 Day Control (T34):        {d_txt} (IP: {b.plug_day_ip})")

    # ESP32 Lifecheck
    esp_txt = "OFFLINE ⚠️ (Neodpovedá)"
    esp_ip = _find_esp32_ip()
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind(("0.0.0.0", b.UDP_PORT))
        sock.settimeout(2.5)
        sock.sendto(b"PING", ("255.255.255.255", b.UDP_PORT))
        if esp_ip:
            sock.sendto(b"PING", (esp_ip, b.UDP_PORT))
        while True:
            data, addr = sock.recvfrom(1024)
            msg = data.decode("utf-8").strip()
            if msg == "PING":
                continue
            m_txt = "POHYB 👤" if msg == "MOTION:ON" else "KĽUD 🚶"
            esp_txt = f"ONLINE ✅ ({addr[0]}, {m_txt})"
            break
        sock.close()
    except Exception:
        pass
    print(f"📡 ESP32-C3 Senzor:          {esp_txt}")

    # Batéria
    batt = b.get_battery_level()
    b_txt = f"{batt}%" if batt is not None else "N/A"
    print(f"📱 Batéria mobilu:           {b_txt}")

    # Nočný kľud
    is_night = b.check_quiet_hours()
    print(f"🌙 Režim:                    {'NOČNÝ KĽUD (21-7h)' if is_night else 'DENNÝ AKTÍVNY REŽIM'}")
    print("=" * 60)

def main():
    if len(sys.argv) < 2:
        print_help()
        return

    cmd = sys.argv[1].lower()
    args = sys.argv[2:]

    if cmd in ["svetlo", "light", "s"]:
        cmd_svetlo(args)
    elif cmd in ["nabijacka", "charger", "n", "mobil"]:
        cmd_nabijacka(args)
    elif cmd in ["day", "den", "daycontrol", "d"]:
        cmd_day(args)
    elif cmd in ["log", "logy", "logs"]:
        cmd_log(args)
    elif cmd in ["senzor", "sensor", "radar", "esp"]:
        cmd_senzor(args)
    elif cmd in ["hlasitost", "volume", "vol", "v"]:
        cmd_hlasitost(args)
    elif cmd in ["bateria", "battery", "bat"]:
        cmd_bateria()
    elif cmd in ["hudba", "music", "audio", "koledy"]:
        cmd_hudba(args)
    elif cmd in ["stav", "status", "info", "all"]:
        cmd_stav()
    elif cmd in ["help", "-h", "--help"]:
        print_help()
    else:
        print(f"Neznámy príkaz: '{cmd}'")
        print_help()

if __name__ == '__main__':
    main()
