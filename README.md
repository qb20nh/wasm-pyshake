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
| `--package PIL` | 쓰는 패키지. C 코드가 있는 패키지는 `recipes/`에 빌드 방법이 있어야 합니다. 지금은 Pillow만 있습니다. |
| `--mode strip` | 전체 빌드를 만들지 않습니다. 뺀 코드에 닿으면 그 이름을 알리는 오류가 납니다. |
| `--samples`, `--fuzz-seconds`, `--rounds` | 얼마나 오래, 많이 확인할지 정합니다. |
| `--corpus DIR` | 늘 쓰는 입력의 폴더. 문제가 된 입력이 여기에 저장됩니다. 저장소에 함께 커밋하세요. |
| `--compare MODULE:FUNCTION` | 바이트가 달라도 같은 결과로 볼지 정하는 함수. |

나머지는 `wasm-pyshake build --help`를 보세요.

## 지켜야 할 것

- 진입 함수의 결과는 **인자에만** 달려 있어야 합니다. 호출마다 메모리를 처음 상태로 되돌리므로 이전 호출이 남긴 것은 보이지 않습니다. 난수가 필요하면 시드를, 시각이 필요하면 시각을 인자로 받으세요.
- 인자는 `None`, `bool`, `int`, `float`, `str`, `bytes`, `list`, `tuple`, `dict`만 됩니다. 결과는 `str`이나 `bytes`여야 합니다.
- JavaScript의 정수는 `int`가 됩니다. `1.0`도 `int` 1로 갑니다. 2^53보다 큰 정수는 BigInt로 보내세요.

## 일반 파이썬과 다른 점

- 파일, 소켓, 프로세스, 표준 입출력이 없습니다. `sys.stdout`은 `None`입니다.
- 내장 함수의 `__doc__`은 `None`입니다. 프로그램이 `__doc__`이나 `__annotations__`를 읽지 않으면 그것도 뺍니다. 표준 라이브러리만 읽는 경우에는 알아채지 못합니다.
- WebAssembly의 파이썬은 32비트입니다. `set`을 도는 순서와 일부 `math` 함수의 마지막 자리가 다를 수 있습니다. 결과가 여기에 달려 있으면 정렬하거나 반올림하세요. 빌드가 이런 차이를 찾으면 알려 줍니다.
- `vars()`, `dir()`, `globals()`, `__dict__`로 이름을 훑는 코드는 빠진 이름을 알아채지 못할 수 있습니다. 그런 곳은 `report.txt`에 나옵니다.

## 개발

```bash
uv sync
uv run pytest                                        # 빠른 테스트
WASM_PYSHAKE_WORK=~/.cache/wasm-pyshake uv run pytest -m slow -n0   # 실제로 빌드하는 테스트
WASM_PYSHAKE_WORK=~/.cache/wasm-pyshake node --test tests/js/*.test.js
```

설계는 [docs/superpowers/specs](docs/superpowers/specs), 크기 실험은 [docs/experiments](docs/experiments)에 있습니다.
