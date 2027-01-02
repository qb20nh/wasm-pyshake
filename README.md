# wasm-pyshake

파이썬 프로그램을 작은 WebAssembly 파일로 만듭니다. 쓰지 않는 코드와 데이터를 목록 없이 자동으로 뺍니다. CPython 자체와 C로 된 부분도 포함합니다.

## 사용법

입력의 범위를 [Hypothesis](https://hypothesis.readthedocs.io) 전략으로 선언한 함수를 하나 만듭니다.

```python
# app.py
from hypothesis import strategies as st
from wasm_pyshake import entry

@entry(name=st.text(max_size=20), times=st.integers(0, 5))
def greet(name, times):
    return name * times
```

```bash
uv run wasm-pyshake build app:greet --path . --out dist
```

처음에는 CPython을 컴파일하므로 몇 분 걸립니다. Python 3.14, Node 22 이상, `make`가 필요하고, Emscripten은 알아서 내려받습니다.

브라우저에서는 `dist`를 올려 두고 이렇게 부릅니다. 계산하는 동안 화면이 멈추지 않도록 Web Worker 안에서 쓰는 것이 좋습니다.

```js
import { loadPython } from "./dist/python.js";
const python = await loadPython(new URL("./dist/", import.meta.url));
await python.call({ name: "ab", times: 2 }); // "abab"
```

## 어떻게 줄이나

1. 진입 함수에서 닿는 파이썬 코드만 남깁니다.
2. CPython과 C 라이브러리를 고치지 않고 `full.wasm`으로 링크합니다.
3. 선언한 범위에서 입력을 만들어 실행합니다. 새 분기나 새 C 코드에 닿은 입력을 바꿔 가며 더 깊이 들어갑니다.
4. 실행된 부분만 남깁니다. 파이썬은 함수, C는 블록 단위입니다. 남은 코드가 참조하지 않는 데이터도 뺍니다.
5. 새 입력으로 일반 파이썬과 결과를 비교합니다. 뺀 코드가 필요했던 입력은 측정에 넣고 다시 만듭니다.

실행 중에 뺀 코드에 닿으면 멈추고, 전체 빌드를 받아 그 호출을 처음부터 다시 합니다. 그래서 측정에서 놓친 것이 있어도 결과는 같고, 내려받기만 한 번 늘어납니다.

경우의 수가 유한하고 작으면(기본 10,000 이하) 모든 입력을 실행합니다. 이때는 선언한 범위 안에서 전수 확인입니다. 그렇지 않으면 **증명이 아니라 추정**이고, `report.txt`에 뺀 코드가 필요할 확률의 상한이 나옵니다.

## 옵션

| 옵션 | 뜻 |
|---|---|
| `--package PIL` | 쓰는 패키지. C 코드가 있는 패키지는 `recipes/`에 빌드 방법이 있어야 합니다. 지금은 Pillow(`PIL`), NumPy(`numpy`), pandas(`pandas`), SciPy(`scipy`), scikit-learn(`sklearn`), Matplotlib(`matplotlib`), OpenCV(`cv2`, 신경망·카메라·창 제외)가 있습니다. |
| `--mode strip` | 전체 빌드를 만들지 않습니다. 뺀 코드에 닿으면 그 이름을 알리는 오류가 납니다. |
| `--exact` | 측정한 입력이 쓰지 않은 코드와 데이터를 **모두** 뺍니다. 훨씬 작고 빨리 시작하지만, 전체 빌드가 필요한 호출이 늘 수 있습니다. 아래를 보세요. |
| `--browser webp` | Pillow의 WebP 저장을 브라우저가 대신합니다. 훨씬 빠르지만 애니메이션 파일이 커지고 픽셀이 조금 다를 수 있습니다. WebP를 저장할 수 없는 브라우저는 전체 빌드를 받습니다. |
| `--samples`, `--fuzz-seconds`, `--rounds` | 얼마나 오래, 많이 확인할지 정합니다. |
| `--corpus DIR` | 늘 쓰는 입력의 폴더. 문제가 된 입력이 여기에 저장됩니다. 저장소에 함께 커밋하세요. |
| `--compare MODULE:FUNCTION` | 바이트가 달라도 같은 결과로 볼지 정하는 함수. |

나머지는 `wasm-pyshake build --help`를 보세요.

## `--exact`: 쓰지 않는 코드와 데이터 0

기본 빌드는 다른 입력이 쓸 법한 코드를 조금 남기고, 남은 코드가 닿을 수 있는 데이터를 모두 남깁니다. `--exact`는 실제로 실행된 블록과 실제로 읽힌 바이트만 남깁니다.

파이썬이 시작하는 일도 빌드할 때 끝냅니다. 측정한 입력으로 몇 번 불러 캐시까지 채운 뒤의 메모리를 파일에 넣습니다. 시작할 때만 필요한 코드와 `app.bin`은 없고, 내려받는 것은 `runtime.wasm`과 작은 `python.js` 둘뿐입니다. 이전 호출을 기억해서 결과가 달라지는 프로그램은 호출 없이 시작 직후의 메모리를 씁니다.

빠진 데이터는 0으로 읽혀 조용히 틀린 결과를 낼 수 있습니다. 그래서 메모리를 읽는 모든 명령이 먼저 그 바이트가 있는지 확인하고, 없으면 멈춰 전체 빌드로 다시 계산합니다. 확인은 명령 하나라서 호출이 1.5배쯤 느려지는 정도입니다.

프로그램이 쓸 수 있는 메모리는 얼렸을 때보다 128MB 더, 또는 측정에서 가장 많이 쓴 양의 두 배까지입니다. 더 필요한 호출은 전체 빌드로 넘어갑니다. 확인에 쓰는 주소까지 합쳐 그 두 배의 주소 공간을 잡지만, 실제로 쓰는 메모리는 늘지 않습니다.

모든 빌드는 끝나면 완성된 파일을 측정한 입력으로 다시 실행해서, 한 번도 실행되지 않은 블록과 한 번도 읽히지 않은 바이트, 그리고 아무 일도 하지 않는 함수를 셉니다. `report.txt`에 나옵니다.

```
Of runtime.wasm, 0 of 63,333 blocks of code never ran, and 0 of 153,906 bytes of data were never read.
0 of 2,956 entries of the function table and 0 functions only stop the program.
```

아무 유니코드 글자나 받는 프로그램에는 맞지 않을 수 있습니다. 파이썬의 글자 표에는 글자마다 항목이 있어서, 측정에 없던 글자가 오면 전체 빌드가 필요합니다. 빌드는 U+024F까지의 글자를 모두 넣어 봅니다. 그 밖의 글자가 흔하면 기본 빌드를 쓰거나 `--corpus`에 실제 글을 넣으세요.

세지 않는 것: 뺀 코드 자리에 남은 `unreachable` 한 바이트, 값이 0인 데이터(파일에 들어가지 않습니다), 형식 선언, JavaScript가 이름으로 찾는 함수 세 개 안팎의 빈 껍데기. 측정한 입력 기준이므로, 다른 입력이 무엇을 쓸지는 말해 주지 않습니다.

## 지켜야 할 것

- 진입 함수의 결과는 **인자에만** 달려 있어야 합니다. 호출마다 메모리를 처음 상태로 되돌리므로 이전 호출이 남긴 것은 보이지 않습니다. 난수가 필요하면 시드를, 시각이 필요하면 시각을 인자로 받으세요. 시계는 호출마다 2025-01-01 00:00 UTC에서 시작하고, `os.urandom`과 시드 없는 난수도 매번 같습니다. **비밀번호나 토큰을 만드는 데 쓰지 마세요.**
- 인자는 `None`, `bool`, `int`, `float`, `str`, `bytes`, `list`, `tuple`, `dict`만 됩니다. 결과는 `str`이나 `bytes`여야 합니다.
- JavaScript의 정수는 `int`가 됩니다. `1.0`도 `int` 1로 갑니다. 2^53보다 큰 정수는 BigInt로 보내세요.

## 일반 파이썬과 다른 점

- 소켓, 프로세스, 표준 입출력이 없습니다. `sys.stdout`은 `None`입니다.
- 파일은 두 가지뿐입니다. `--package`로 준 패키지의 데이터 파일은 읽을 수 있고, 처음 열 때 브라우저가 내려받습니다. `/tmp` 아래에는 쓸 수 있지만 메모리에만 있고 호출이 끝나면 사라집니다. 링크와 `mmap`은 없습니다. 프로그램 자신의 폴더에 있는 데이터 파일은 넣지 않습니다. 실수로 공개되는 일을 막기 위해서입니다.
- `sys.prefix` 같은 경로는 실제로 없는 `/`입니다. 환경 변수는 어디서나 `HOME`, `LANG`, `PATH`, `PWD`뿐이고 값도 같습니다.
- 내장 함수의 `__doc__`은 `None`입니다. 프로그램이 `__doc__`이나 `__annotations__`를 읽지 않으면 그것도 뺍니다. 함수의 `__doc__`은 뺐더라도 읽으면 알아챕니다. 클래스와 모듈의 것은 표준 라이브러리만 읽는 경우 알아채지 못합니다.
- WebAssembly의 파이썬은 32비트입니다. `set`을 도는 순서와 일부 `math` 함수의 마지막 자리가 다를 수 있습니다. 결과가 여기에 달려 있으면 정렬하거나 반올림하세요. 빌드가 이런 차이를 찾으면 알려 줍니다.
- `Generic` 클래스의 `A[int]`는 `A` 자신이고, `Protocol`은 객체를 만들 수 있는 보통 클래스가 됩니다. 프로그램이 `get_args`나 `runtime_checkable`처럼 타입 정보를 보는 기능을 쓰면 원래대로 남깁니다.
- `dir()`나 `vars().items()`처럼 이름을 모두 훑는 코드는 빠진 이름을 알아채지 못할 수 있습니다. 이름 하나를 찾는 것은 알아챕니다. 그런 곳은 `report.txt`에 나옵니다.

## 개발

```bash
uv sync
uv run pytest                                        # 빠른 테스트
WASM_PYSHAKE_WORK=~/.cache/wasm-pyshake uv run pytest -m slow -n0   # 실제로 빌드하는 테스트
WASM_PYSHAKE_WORK=~/.cache/wasm-pyshake node --test tests/js/*.test.js
```

설계는 [docs/superpowers/specs](docs/superpowers/specs), 크기 실험은 [docs/experiments](docs/experiments)에 있습니다.
