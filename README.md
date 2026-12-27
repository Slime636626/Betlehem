# Betlehem Automation

Plne lokálna offline automatizácia pre vianočný Betlehem založená na **ESP32-C3 SuperMini**, troch **Tuya Smart Plug** zásuvkách (ovládaných lokálne cez `tinytuya` a ARP/MAC) a Android telefóne s **Termuxom**.

## Komponenty

- **`betlehem_local.py`** – hlavná automatizácia:
  - Počúva UDP signály pohybu (`MOTION:ON` / `MOTION:OFF`) z ESP32-C3 na porte `5005`.
  - Dynamicky zisťuje IP adresy všetkých Tuya zásuviek podľa MAC adries (funguje aj po zmene IP hotspotu).
  - Pri pohybe zapne svetlo a plynulo zvýši hlasitosť (fade-in na ~70 %); po 10 s bez pohybu svetlo vypne a hudbu stíši (fade-out na 0 %).
  - Prehráva MP3 koledy na shuffle & loop bez opakovania z `~/storage/music/Koledy` (v telefóne `Internal storage/Music/Koledy`, podporuje aj podpriečinky).
  - Udržuje batériu telefónu v cykle 20 % – 80 % cez nabíjaciu zásuvku.
  - O 21:00 vypne Day Control zásuvku (napájanie ESP32) a spustí nočný režim; o 07:00 ju opäť zapne.
  - Kompaktný jednoriadkový dashboard dole v Termuxe, logovanie zmien s časom a rotácia posledných 10 log súborov v `~/betlehem_logs/`.
- **`ovladaj.py`** – CLI nástroj na manuálne ovládanie a diagnostiku.
- **`esp32_firmware/esp32_firmware.ino`** – firmware pre ESP32-C3 (GPIO 5 `INPUT_PULLUP` z optočlena, `LOW` = pohyb, modrá LED na GPIO 8, UDP broadcast + gateway + dynamické cielenie z `PING`).

## Nastavenie

1. **Python konfigurácia**:
   ```bash
   cp config.example.py config.py
   ```
   Vyplň MAC adresy, `device_id`, `local_key` a verziu protokolu pre svoje Tuya zásuvky a MAC adresu ESP32.

2. **ESP32 firmware**:
   ```bash
   cp esp32_firmware/secrets.example.h esp32_firmware/secrets.h
   ```
   Vyplň `WIFI_SSID` a `WIFI_PASSWORD` hotspotu a nahraj `esp32_firmware/esp32_firmware.ino` na ESP32-C3.

3. **Termux (Android)**:
   - Nainštaluj `python`, `sox` (príkaz `play`), `termux-api` a balík `tinytuya`.
   - Spusti `termux-setup-storage` a nakopíruj MP3 koledy do `Internal storage/Music/Koledy` (cez USB alebo správcu súborov).
   - Nahraj `betlehem_local.py`, `ovladaj.py` a `config.py` do `~/` (voliteľne skopíruj `ovladaj.py` do `$PREFIX/bin/ovladaj` a nastav `chmod +x`).

## Použitie

```bash
python3 ~/betlehem_local.py

ovladaj stav
ovladaj svetlo on | off | stav
ovladaj nabijacka on | off | stav
ovladaj day on | off | stav
ovladaj senzor [watch]
ovladaj hlasitost [0-100]
ovladaj bateria
ovladaj hudba play | stop
ovladaj log [pocet_riadkov]
```
