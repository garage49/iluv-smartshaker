# 캡처 가이드 — iPhone에서 쉐이커의 통신 뜨기

프로토콜은 2026-12-01의 캡처 세 개로 읽었고 결과는 `docs/protocol.md`에 있다. 이 문서는
캡처를 **다시 뜰 때**의 방법이다(펌웨어가 바뀌었을 때, 모르는 명령을 확인할 때).

캡처는 iPhone의 HCI(링크 암호화 **위**)에서 뜨므로 ATT 값이 평문으로 보인다.

> 캡처 파일에는 그 시간 동안 iPhone이 주고받은 **모든 Bluetooth 통신**이 들어간다
> (다른 기기, 그리고 쉐이커가 읽어 가는 폰의 알림 내용 포함). `captures/`는 git에서
> 제외되어 있다. 밖으로 내보내지 말고, 분석이 끝나면 지운다.

## 준비 (1회)

1. iPhone **Safari**에서 `https://developer.apple.com/bug-reporting/profiles-and-logs/`
   → **Bluetooth** 프로파일 설치 → 재부팅.
2. iPhone을 이 Mac에 **케이블로** 연결하고 잠금을 푼 뒤 "신뢰". (Wi-Fi 연결로는 캡처되지 않는다.)
3. App Store에서 iLuv SmartShaker 3 앱 설치. 이름에 "3"이 붙은 앱이다(이전 모델용 앱이 따로 있다).

## 뜨기

```bash
tools/capture_ios.sh <이름>          # captures/<이름>.pcap, Ctrl-C로 종료
tools/capture_ios.sh <이름> 900      # 길어도 900초
pkill -INT idevicebtlogger           # 다른 터미널에서 끝내기
```

패킷이 0개면 프로파일을 다시 설치하고 재부팅한다. 그래도 안 되면 Xcode Additional
Tools의 PacketLogger(`File → New iOS Trace`)로 받아 `.pklg`로 저장한다.

앱에서 동작을 **하나씩, 몇 초 사이를 두고** 하고, 한 순서를 적어 둔다. 쉐이커의 연결
간격이 0.5초쯤이라 붙여서 하면 어느 프레임이 어느 동작인지 헷갈린다.

알아 둘 것:

- **앱은 첫 연결에서 묻지 않고 펌웨어를 올린다.** 그 사이 쉐이커가 다른 주소(+1)로
  잠깐 다시 뜬다.
- **앱을 종료하면 쉐이커의 보고가 끊긴다.** 앱이 FFD2의 CCCD를 끄기 때문이다. 알람이
  울릴 때나 버튼을 누를 때의 보고를 보려면 앱을 켜 둔다.
- **폰은 본딩된 쉐이커와 계속 연결해 둔다.** 그래서 두 번째 캡처부터는 연결이 이미
  있는 상태에서 시작한다(아래 `--connection`).

## 읽기

폰은 여러 기기와 동시에 통신하므로 파서는 모든 것을 기기(Bluetooth 주소)별로 나눈다.
기본 출력은 캡처 안의 SmartShaker(자기 속성에 FFD1이 있는 기기)만 보여 준다.

```bash
V=.venv/bin/python
P="$V tools/parse_bt_capture.py"
$P captures/first-pairing.pcap --summary     # 개수만. 내용은 찍지 않는다
$P captures/first-pairing.pcap --map         # 쉐이커의 handle → UUID. 주소도 여기서 확인
$P captures/first-pairing.pcap --security    # 페어링·본딩·암호화 판정
$P captures/first-pairing.pcap               # FFD1/FFD2 타임라인
$V tools/shaker_cli.py decode 01 0b 07 00 01 00 01 0f 15 0a    # 프레임 하나를 말로
```

- `--device <주소>`: 그 기기만 본다. `--all`: 모든 ATT PDU를 이름과 바이트로 본다
  (`--device` 없이 쓰면 다른 기기의 통신이 나온다).
- `--ffd1-only`: FFD1 프레임만, 한 줄에 하나.

### 디스커버리가 없는 캡처

iOS는 본딩된 기기의 속성을 기억하고 다시 조회하지 않는다. 나중 캡처에는 쓰기만 있고
디스커버리가 없다. 첫 페어링 캡처의 것을 빌려 쓴다:

```bash
$P captures/commands.pcap --handles-from captures/first-pairing.pcap
```

### 연결이 캡처보다 먼저 있었던 캡처

연결 이벤트가 캡처에 없으면 파서는 그 연결의 주소를 모르고 `conn-0x005c`처럼 부른다.
쉐이커의 프레임이 안 보이면 파서가 그런 연결의 목록을 알려 준다. 하나씩 들여다보고
(`--device conn-0x005c --all`) 쉐이커의 것을 알려 준다:

```bash
$P captures/commands.pcap --handles-from captures/first-pairing.pcap \
   --connection 0x005c=aa:bb:cc:dd:ee:ff
```

쉐이커의 연결은 handle `0x001e`에 `01`로 시작하는 값을 쓰는 연결이다.

## 링크 보안 판정

| `--security` verdict | 연결을 쥐는 쪽이 할 일 |
|---|---|
| `UNENCRYPTED … writes need no bond` | 페어링 없이 연결만 한다 |
| `Just Works … a bond is stored` | 조작 없이 페어링하고 본드를 저장한다 |
| `passkey or numeric comparison` | passkey를 넣는 절차가 필요하다 |

SmartShaker 3은 두 번째다(`docs/protocol.md`).

## 캡처 없이 확인하기

모르는 명령은 캡처보다 직접 보내 보는 쪽이 빠르다. 쉐이커는 한 번에 central 하나이므로
폰의 Bluetooth를 끄고 한다.

- 이 Mac에서: `tools/shaker_cli.py`의 `monitor`, `status`, `vibrate`, `send`. macOS의
  Bluetooth 권한이 필요하다. 권한이 없으면 오류 없이 exit 134로 끝난다. 그때는 시스템
  설정 → 개인정보 보호 및 보안 → Bluetooth에 그 명령을 실행하는 터미널 앱을 추가한다.
- 벤치 보드에서: `tests/esphome/bench-s3.yaml`이 알람 명령과 raw 프레임을 native API의
  action으로 내놓는다.

Nordic buttonless DFU 특성(`8EC90003-…`)에는 쓰지 않는다. 쉐이커가 bootloader로 재부팅한다.
