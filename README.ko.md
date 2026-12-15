[简体中文](README.md) · [English](README.en.md) · [한국어](README.ko.md) · [日本語](README.ja.md)

# TF2 클립 작업대 · TF2 Clip Workbench

Team Fortress 2 데모에서 플레이어, 시간, 병과, 처치 방식으로 원하는 장면을 찾으세요. 타임라인에서 장면을 확인하고 시작점과 종료점을 조정한 뒤 여러 클립을 한 번에 MP4로 녹화할 수 있습니다.

**[Windows x64 단일 EXE 다운로드](https://github.com/TiAmo-ssx/TF2-Clip-Workbench/releases/latest/download/TF2-Clip-Workbench.exe)** · [릴리스 정보 및 체크섬](https://github.com/TiAmo-ssx/TF2-Clip-Workbench/releases/latest) · [재생 위치 이동 실측 자료(중국어)](docs/tick-seeking.md)

![예시 데이터로 클립 두 개를 선택하고 시작점과 종료점을 조절하는 한국어 화면](docs/workbench.ko.png)

## 언어 변경

오른쪽 위 **简体中文** 메뉴에서 **한국어**를 선택하세요. English와 日本語도 지원합니다. 웹 화면에서 언어를 변경하면 검색 조건, 선택한 클립, 조정한 시작점과 종료점이 유지됩니다. 실행 창에서 변경한 경우 열려 있는 브라우저 탭을 새로고침하세요. 선택한 언어는 기본 데이터 폴더의 `workbench.sqlite3.language`에 저장되므로 라이브러리를 바꾸거나 다시 실행해도 유지됩니다.

화면, 무기명, 병과, 렌더링 상태와 CSV에 선택한 언어가 적용됩니다. 닉네임, 메모, 프리셋 이름, 파일명과 원본 이벤트 ID는 그대로 유지됩니다. 파일 선택 창은 브라우저와 Windows의 언어 설정을 따릅니다.

## 첫 영상 만들기

1. Windows 10 또는 11 x64에서 `TF2-Clip-Workbench.exe`를 실행하세요. 기본 브라우저가 열리면 작업하는 동안 실행 창을 열어 두세요. 분석기와 FFmpeg가 포함되어 있습니다. 데모 분석, 클립 검색, 보관 및 CSV 내보내기는 게임을 실행하지 않아도 됩니다.
2. **데모 가져오기**에서 `tf/demos`의 신뢰할 수 있는 `.dem` 파일을 고르거나 파일 또는 폴더의 전체 경로를 입력하세요. 브라우저로 업로드하면 복사본을 보관하고 경로를 입력하면 원본 위치에서 색인을 만듭니다.
3. **클립 찾기**에서 닉네임, 데모 내 번호(예시 `#202`), Steam ID로 플레이어를 찾으세요. **모든 데모**에서는 Steam ID로 여러 데모를 검색하고 이전 닉네임도 사용할 수 있습니다. `06:30.250` 형식의 시간, 초 또는 틱 범위를 지정하고 **하이라이트**나 **8초 내 3킬**을 눌러 보세요.
4. 타임라인 표시를 눌러 시작 틱과 종료 틱을 조정하세요. **클립 보관**을 누르면 **보관함**에서 메모와 녹화 상태를 변경하거나 선택한 상태의 목록을 CSV로 내보낼 수 있습니다.
5. 실제 게임 영상을 녹화하려면 Steam에 로그인하고 TF2와 해당 맵을 설치하세요. 여러 페이지에서 원하는 결과를 선택하고 **MP4 일괄 렌더링**을 누른 뒤 시점을 확인하세요. 처음에는 1080p 60 FPS를 권장합니다. **영상 렌더링**에서 진행률을 확인하고 미리 보거나 다운로드할 수 있습니다.

업데이트할 때는 기존 실행 창을 닫고 EXE를 교체하세요. 기존 라이브러리를 그대로 사용합니다. EXE는 코드 서명이 없습니다. PowerShell에서 `Get-FileHash .\TF2-Clip-Workbench.exe -Algorithm SHA256` 값과 같은 버전의 `SHA256SUMS.txt`를 비교하세요. 소스 코드 압축 파일에는 EXE가 없습니다.

## 검색 및 재생

- **하이라이트**에서 솔저 로켓 공중 처치, 스나이퍼 공중 처치, 파이로 로켓 반사 처치, 활 처치, 활 헤드샷, 점착 폭탄 처치를 찾을 수 있습니다. 활 헤드샷은 한 번만 집계됩니다. 이전 색인은 **데모 관리**에서 재분석하면 공중 상태 정보가 보충됩니다. 기록이 없으면 미확인 상태로 남습니다.
- 무기는 한국어, 영어, 일본어, 중국어 이름이나 아이템 번호, 이벤트 ID로 검색하세요. 클립 정보에 [TF2 위키](https://wiki.teamfortress.com/wiki/Weapons/ko) 링크가 있습니다. 단시간 연속 처치는 한 생명 내에서 조건에 맞는 처치를 집계합니다. 한 생명 연속 처치는 검색 범위 밖의 처치도 포함한 누적 수를 사용합니다. 생명 시작 시점이 없으면 확인 가능한 최소 횟수를 표시합니다.
- **데모 관리**에서는 경로 확인, 원본 재연결, 선택 항목 재분석, 처치 틱이나 예상 시작점으로 데모 찾기가 가능합니다. 색인을 제거해도 원본 파일은 유지됩니다. 관련 클립이 있으면 보관함에서 먼저 제거하세요. TF2 Demo Analyzer의 기존 `tf_demo.db`를 가져올 수 있으며 SHA-256으로 중복을 확인합니다.
- **TF2 재생**에서 시작점이나 직접 입력한 틱으로 이동하세요. 같은 데모와 시점에서 앞으로 이동할 때 더 빠릅니다. 수동으로는 `Shift+F2`를 누르고 **Load**로 데모를 불러온 뒤 재생이 시작되면 **Goto**에 틱을 입력하세요. 일시 정지되면 **Resume**이나 `demo_resume`을 사용하세요. `Completed demo`가 표시되면 다시 불러오세요.

## 녹화 및 영상 관리

- TF2가 실행 중이면 메인 메뉴나 로컬 재생 화면에서 기존 창을 사용합니다. 현재 재생은 교체됩니다. 대전은 먼저 종료하고 녹화 중에는 창을 최소화하거나 해상도를 변경하지 마세요. 출력 비율이 다르면 검은 여백으로 원래 비율을 유지합니다. 두 프로그램은 같은 권한으로 실행하세요.
- TF2가 닫혀 있으면 `-noip -insecure`로 로컬 재생을 시작합니다. 백그라운드 녹화와 90초 대기는 작업대가 실행한 게임에만 적용됩니다. 화면이 검게 나오면 백그라운드 녹화를 끄세요. 현재 Steam 세션을 사용하며 비밀번호를 저장하지 않습니다. 필요하면 Steam에서 오프라인 모드를 선택하세요.
- 한 번에 최대 100개를 제출할 수 있습니다. 같은 데모와 시점에서 겹치는 구간은 한 번만 녹화하고 시간순으로 합칩니다. 여러 그룹의 모음 영상도 추가로 만들 수 있습니다. 일부 작업이 실패하거나 취소되면 모음 영상 생성을 건너뛰고 완료된 영상은 유지합니다. 따로 제출한 작업은 독립적으로 처리합니다.
- 기본적으로 처치한 플레이어를 따라갑니다. 개인 데모에는 다른 플레이어의 손, 먼 장면이나 위치 정보가 없을 수 있습니다. 보이는 범위에 맞춰 앞뒤 여백을 줄이고 처치 장면이 없으면 중지합니다. 원본 시점, 해당 플레이어의 개인 데모 또는 전체 SourceTV 녹화를 사용해 보세요. HUD를 숨기면 처치 알림도 사라집니다.
- 720p, 1080p, 1440p와 30, 60, 120 FPS를 지원합니다. Source Recorder와 FFmpeg로 H.264 MP4를 만들고 소리를 포함하면 AAC를 사용합니다. 게임과 출력 드라이브에 충분한 공간을 확보하세요. 실험적인 틱 이동 가속은 5초 이상 건너뛸 때 적용됩니다. 소리나 영상에 문제가 있으면 끄세요.
- **영상 렌더링**에서 영상명, 원본 데모명, 메모 또는 틱으로 검색하세요. 예상 프레임 진행률과 소요 시간을 확인할 수 있습니다. 이름을 바꾸면 로컬 MP4 파일명도 바뀌므로 편집기에서 다시 연결해야 할 수 있습니다. 영구 삭제는 해당 MP4와 기록을 제거합니다. 원본 데모, 보관한 클립, 별도로 다운로드한 파일은 유지됩니다. 재시작하면 완료된 작업은 복구되며 미완료 작업은 다시 제출해야 합니다.

## 저장 경로

웹 화면은 이 PC의 루프백 주소에서 실행됩니다. **저장 경로**에서 라이브러리와 영상 폴더를 따로 지정하세요. EXE의 기본 경로는 `%LOCALAPPDATA%\TF2-Clip-Workbench`, 소스 버전은 `data`입니다. 영상 기본 하위 폴더는 `renders\workbench`입니다. `CLIP_WORKBENCH_DATA`로 기본 경로를 지정할 수 있습니다. 경로 설정은 기본 폴더의 `workbench.sqlite3.paths.json`에 남습니다.

라이브러리 복사는 색인, 보관한 클립, 프리셋과 업로드한 데모를 복사하며 원래 라이브러리도 유지합니다. 기존 라이브러리를 열려면 `workbench.sqlite3`가 있는 폴더를 고르고 복사 옵션을 해제하세요. 비어 있는 폴더에서는 새 라이브러리를 만듭니다. 작업 대기열이 끝나면 편집 내용을 저장한 뒤 경로를 변경하고 다른 탭을 새로고침하세요. 영상 저장 폴더를 바꿔도 이전 영상은 원래 위치에서 계속 관리할 수 있습니다. 직접 이동할 때는 MP4와 같은 ID의 JSON 파일도 함께 옮기세요.

## 빌드 및 테스트

프로젝트 루트에서 Python 3.11 이상과 Rust 1.91 이상을 사용하세요. `--lang`은 `zh-CN`, `en`, `ko`, `ja`를 지원합니다. TF2를 찾지 못하면 `TF2_GAME_DIR`에 `tf` 폴더를 지정하세요. `CLIP_WORKBENCH_PARSER`와 `TF2_FFMPEG`로 실행 파일을 지정할 수 있습니다.

```powershell
New-Item -ItemType Directory -Force -Path bin
cargo build --locked --release --bins --manifest-path parser/Cargo.toml
Copy-Item parser/target/release/tf2-clip-parser.exe bin/
Copy-Item parser/target/release/tf2-position-replay.exe bin/
python -m pip install -r requirements.txt
python -m unittest discover -s tests
python run.py --lang ko serve
```

Windows x64 단일 EXE를 만들려면 Tcl/Tk가 포함된 Python 3.13, Rust MSVC, Visual Studio C++ Build Tools를 설치하세요. 결과는 `dist`에 저장됩니다. 개인 데이터 폴더는 포함하지 않습니다.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe build_windows.py
```

## 라이선스 및 기여

[MIT 라이선스](LICENSE) · [제3자 고지](THIRD_PARTY_NOTICES.txt) · [포함된 구성 요소 및 FFmpeg GPLv3 소스](assets/components.txt). Valve와 독립적인 프로젝트입니다. [TF2 Demo Analyzer](https://github.com/TiAmo-ssx/TF2-Demo-Analyzer), [tf-demo-parser](https://crates.io/crates/tf-demo-parser), [공식 TF2 위키 기여자](https://wiki.teamfortress.com/wiki/Help:Recording_demos)에게 감사드립니다.
