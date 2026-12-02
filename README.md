# iLuv SmartShaker 3 — ESPHome component와 BLE 프로토콜

iLuv SmartShaker 3(베개 밑에 두는 진동 알람)를 공식 앱 없이 쓰기 위한 것이다. ESP32의
ESPHome 펌웨어가 쉐이커와 BLE로 직접 연결하고, Home Assistant에는 평범한 ESPHome 기기의
엔티티로 보인다.

제조사와 관계없는 작업이다. 프로토콜은 공식 앱의 Bluetooth 통신을 관찰해서 읽었다
(`docs/protocol.md`). 보증은 없다.

## 상태

- 프로토콜: 명령 13개와 보고 5개를 확인했다. 쉐이커 펌웨어(software revision) 3.7 기준이다.
- component: ESP32-S3(ESPHome 2026.11.1, esp-idf)에서 실제 쉐이커로 동작을 확인했다.
  페어링, 진동, 알람, 쉐이커의 보고, 재시작과 OTA 뒤의 재연결. ESP32-C3로는 컴파일까지 했다.
- 아직 보지 않은 것: 며칠 단위의 안정성, 연결을 쥐고 있을 때 쉐이커의 배터리 소모.

## 쓰는 법

호스트(ESP32) YAML에 넣는다. 호스트는 `esp32_ble_tracker`, `time`, `api`를 갖고 있어야 한다.

```yaml
substitutions:
  smartshaker_mac: "AA:BB:CC:DD:EE:FF"        # 쉐이커의 Bluetooth 주소
  smartshaker_device_name: "Bedroom Bed Shaker"
  smartshaker_area: "Bedroom"
  smartshaker_time_id: my_time                 # 호스트의 time component의 id

external_components:
  - source: github://garage49/iluv-smartshaker@<tag>
    components: [iluv_smartshaker]

packages:
  smartshaker: github://garage49/iluv-smartshaker/packages/smartshaker.yaml@<tag>
```

**붙이기.** 쉐이커는 한번 페어링되면 그 기기의 연결만 받는다. 호스트가 이 설정으로 돌고
있는 상태에서 쉐이커의 **snooze 버튼을 10초** 누른다(LED가 파랗게 깜빡인다). 호스트가 몇 초
안에 스스로 연결하고 페어링한다. 그 뒤로는 재시작해도, OTA를 해도 알아서 다시 붙는다.
호스트의 flash를 지우면 본드가 사라지므로 버튼을 다시 눌러야 한다. 쉐이커의 reset 버튼은
본드를 지우지 않는다.

공식 앱과 같이 쓸 수는 없다. 쉐이커는 한 번에 한 기기와만 연결한다.

## Home Assistant에 보이는 것

모든 엔티티는 ESPHome sub-device에 놓인다. 호스트를 바꿔도 entity id가 그대로다.

| 엔티티 | 종류 | 내용 |
|---|---|---|
| Pulse | button | 진동 한 번, 약 1.2초 |
| Vibrate | button | Vibration duration만큼 진동 |
| Stop vibration | button | 진행 중인 진동을 멈춘다 |
| Alarm N | switch | 그 알람이 켜져 있는가 |
| Alarm N time | time | 울리는 시각 |
| Alarm N days | select | Every day / Weekdays / Weekends / Once |
| Alarm N strength | number 1–5 | |
| Alarm | event | `ringing`, `snoozed`, `ended` |
| Alarms silenced | binary sensor | 쉐이커의 알람 스위치가 알람을 막고 있다 |
| Vibration strength | number 1–5 | Pulse와 Vibrate의 세기 |
| Vibration duration | number 1–60 s | Vibrate의 길이 |
| Snooze interval | number 1–60 min | |
| Power, Charging, Connected | binary sensor | 진단 |
| Battery, Signal strength, Software revision | sensor | 진단 |

패키지에는 알람 칸이 둘 있다. 쉐이커는 20칸까지 받는다. 칸을 늘리려면 패키지의 네
목록(`alarms`, `alarm_times`, `alarm_days`, `alarm_strengths`)에 항목을 하나씩 더한다.

자동화용 서비스가 하나 있다: `esphome.<host>_smartshaker_vibrate(duration, strength)`.
사람이 맞춰 둔 Vibration duration과 Vibration strength를 건드리지 않고 진동시킨다.

## 알람이 동작하는 방식

- 알람은 **쉐이커 안에** 저장되고 쉐이커가 스스로 울린다. 호스트나 Home Assistant가 꺼져
  있어도 울린다.
- 쉐이커는 알람의 내용을 알려 주지 못한다. 그래서 **호스트가 알람 표의 원본**을 flash에
  갖고, 연결할 때마다 표의 모든 칸을 쉐이커에 다시 쓴다. 쉐이커에 켜져 있는 알람 중 표에
  없는 것은 지운다.
- 한 번만 울리는 알람(Once)은 울리고 나면 꺼진다.
- 쉐이커의 시계는 호스트가 맞춘다: 연결할 때와 한 시간마다 호스트의 현지 시각을 쓴다.

## 디렉터리

```
components/iluv_smartshaker/   ESPHome external component (C++)
  protocol.h                     기기에 대해 아는 것 전부(맨 위 주석)와 프레임의 바이트
  iluv_smartshaker.{h,cpp}       hub: 연결 순서, 알람 표, 명령, 보고 처리
  *.py                           설정 스키마, action, 엔티티 플랫폼
packages/smartshaker.yaml      호스트 YAML이 include하는 패키지
docs/
  protocol.md                    프로토콜 명세와 그 근거가 된 프레임
  capture-guide.md               iPhone에서 통신을 캡처하고 읽는 법
smartshaker_ble/               같은 프로토콜의 Python판 (bleak)
tools/
  shaker_cli.py                  scan / dump / monitor / status / vibrate / send / decode
  parse_bt_capture.py            iPhone HCI 캡처 → 기기별 ATT, handle→UUID, 링크 보안 판정
  capture_ios.sh                 iPhone HCI 캡처 (idevicebtlogger)
tests/                         pytest, 그리고 컴파일 검증용 ESPHome 설정
```

## 개발

```bash
uv venv --python 3.14 .venv
uv pip install --python .venv/bin/python -r requirements-dev.txt
.venv/bin/python -m pytest
.venv/bin/esphome compile tests/esphome/minimal.yaml     # 패키지를 ESP32-C3로 컴파일
```

`tests/esphome/bench-s3.yaml`은 쉐이커를 옆에 두고 쓰는 ESP32-S3 벤치 펌웨어다. 쉐이커의
주소와 시간대는 저장소에 없는 `tests/esphome/secrets.yaml`에서 읽는다(파일 머리의 설명 참고).

첫 컴파일은 ESP-IDF 툴체인을 내려받는다(수 GB). iPhone 캡처에는
`brew install libimobiledevice`가 필요하다.

## 알아 둘 것

- 쉐이커의 Nordic DFU 특성(`8EC90003-…`)에는 쓰지 않는다. 쉐이커가 bootloader로 재부팅한다.
  이 component는 그 특성을 건드리지 않는다.
- 공식 앱은 첫 연결에서 묻지 않고 쉐이커의 펌웨어를 올린다. 프로토콜은 3.7에서 읽었다.
- 아무도 버튼을 누르지 않아 알람이 저절로 멎을 때 쉐이커가 무엇을 보내는지는 아직 모른다.
  그 밖의 모르는 것은 `docs/protocol.md`의 끝에 있다.
