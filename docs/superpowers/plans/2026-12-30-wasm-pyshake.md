# wasm-pyshake 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 진입 함수와 입력 전략만 받아, 제거 목록 없이 작은 WebAssembly 파이썬을 만드는 명령줄 툴.

**Architecture:** 정적 분석이 파이썬 코드를 `app.bin`(닿는 코드)과 `full.bin`(전체)으로 나눈다. CPython과 C 확장은 고치지 않고 정적 링크해 `full.wasm`을 만들고, 퍼징으로 잰 블록만 남겨 `runtime.wasm`을 만든다. 뺀 곳에 닿으면 전체 빌드로 그 호출을 다시 한다. 새 입력으로 결과를 비교하고, 전체 빌드가 필요했던 입력은 다음 빌드의 측정에 넣는다.

**Tech Stack:** Python 3.14(host도 툴이 빌드), Hypothesis 6.179 이상, Emscripten 5.0.3(`wasm-opt` 포함), Node 22 이상, uv, pytest, `node --test`.

**Spec:** `docs/superpowers/specs/2026-12-30-wasm-pyshake-design.md`

## Global Constraints

- 버전 고정: CPython 3.14.2, Pillow 12.2.0, FreeType 2.14.3, libwebp 1.6.0, Emscripten 5.0.3. 주소와 SHA-256은 gh-space-shooter `web/runtime/build.sh`의 값을 그대로 쓴다.
- 툴과 레시피에 "안 쓰는 이름" 목록을 두지 않는다. 레시피에는 빌드에 필요한 것(소스, 플래그, 호출 규약 수정)만 둔다.
- 실행된 코드만 첫 파일에 남기고, 고치지 않은 전체 빌드를 따로 둔다. 데이터는 남은 코드가 참조하지 않는다고 확인된 것만 뺀다.
- 기본은 안전 모드. 완전 제거 모드는 `--mode strip`.
- 줄이기 전 wasm과는 모든 형식을 바이트로 비교한다. 일반 파이썬과는 GIF·SVG는 바이트, WebP는 픽셀과 프레임 시간으로 비교한다.
- 크기는 gzip -9 기준. 목표는 처음 받는 파일(`runtime.wasm` + `app.bin` + JS)의 합 약 620KB 이하.
- `wasm-opt`에는 늘 `--all-features --disable-custom-descriptors`를 준다. 내보낸 이름은 짧아지므로 이름에 의존하지 않는다.
- 보고서에는 "퍼징은 증명이 아니다"라는 문장을 넣는다.
- 작업은 `wasm-pyshake`의 `design`에서 딴 브랜치에서 한다. gh-space-shooter의 `main`과 `feat/github-pages`에는 푸시하지 않는다.
- 느린 테스트는 `@pytest.mark.slow`로 표시하고, `WASM_PYSHAKE_WORK`가 가리키는 작업 폴더의 다운로드와 오브젝트를 다시 쓴다.

## 설계 문서를 구체화한 결정

1. **빠진 것에 닿으면 그 호출을 처음부터 다시 한다.** `runtime.wasm`과 `app.bin`에는 측정에서 실행된 것만 둔다. 뺀 C 블록에 닿으면 `unreachable`로, 뺀 파이썬 함수에 닿으면 `_wasm_pyshake.missing()`으로 멈추고, 새 인스턴스를 `full.wasm`과 `full.bin`으로 시작해 다시 실행한다. 진입 함수는 이전 호출의 상태에 기대면 안 된다.
2. **빠진 이름을 찾는 방법.** 정적 분석은 코드에 적힌 이름은 모두 남긴다. 놓칠 수 있는 것은 실행 중에 만든 이름이다. 그래서 `getattr`, `hasattr`, 동적 import가 실패할 때, 그 이름이 뺀 이름의 블룸 필터(이름당 10비트)에 있으면 1번의 다시 실행을 일으킨다. 잘못 걸려도 결과는 맞다. `vars()`, `__dict__`, `dir()`, `globals()`로 훑는 코드는 이 방법으로 잡히지 않으므로 보고서에 위치를 적는다.
3. **GC 대신 메모리를 되돌린다.** 시작 직후의 메모리를 보관했다가 호출마다 되돌린다. 순환 참조가 쌓이지 않고 모든 호출이 같은 상태에서 시작한다. 해시 시드도 고정한다. GC는 한 호출 안에서 힙이 256MB를 넘을 때만 돌며, 측정되지 않으면 전체 빌드에만 남는다.
4. **C 이름 테이블을 줄이지 않는다.** 없는 이름은 조용히 `AttributeError`가 되어 원칙을 어긴다. 테이블만 참조하는 함수는 측정이 내용을 비운다. 설계 문서의 "이름을 뺀다"를 이것으로 바꾼다.
5. **입력은 `marshal`로 보낸다.** 인터프리터가 늘 가진 기능이라 `json` 모듈이 필요 없다. 결과는 `bytes`나 `str`이다.
6. **독립 표본.** 전략의 `fuzz_one_input`에 `random.Random(seed).randbytes(8192)`를 주어 뽑는다. Hypothesis의 분포이며, 리스트는 짧은 쪽으로 치우친다(확인함).
7. **유한한 입력은 전부 실행한다.** 인자를 `st.tuples`로 묶어 Hypothesis의 generate 단계로 뽑고, 멈춘 이유가 `nothing left to do`이면 모든 경우를 본 것이다(6.179.0에서 확인함. `fixed_dictionaries`는 키 순서까지 세므로 쓰지 않는다). 모든 인자의 조합이 `--exhaustive-limit`(기본 10,000) 이하면 전수로 측정하고 검사한다. 넘으면 인자마다 따로 전수를 시도해, 유한한 인자의 조합을 모두 돌면서 나머지 인자를 뽑는다.
8. **속성 테스트와 퍼징은 같은 커버리지를 본다.** 신호는 둘이다. 일반 파이썬의 분기(`sys.monitoring`)와, 계측한 wasm에서 처음 실행된 블록(Task 7의 `cov`). 둘 중 하나라도 새로 열면 그 입력을 남기고 변형의 씨앗으로 쓴다. 결과 비교(속성 테스트)도 이렇게 찾은 입력으로 한다. 확률 추정만은 커버리지로 고르지 않은 독립 표본으로 한다.

## Review Focus

- 문자열에 라틴 문자 밖의 글자, 이모지, 짝 없는 서로게이트가 들어온다: 일반 파이썬과 결과가 같다. (Task 3)
- 진입 함수가 예외를 낸다: 파이썬 예외 이름과 메시지가 JS 오류로 나오고, 다음 호출은 정상이다. (Task 4)
- 진입 함수가 비결정적이다(시각, 시드 없는 난수): "결과가 다르다"가 아니라 "시드를 인자로 받으라"고 알린다. (Task 6)
- 빠진 이름의 실패를 코드가 `try/except AttributeError`나 `hasattr`로 삼킨다: 그래도 다시 실행이 일어나 결과가 맞다. (Task 7)
- 추가 파일을 받지 못한다(오프라인, 404): 무엇을 못 받았는지 알리는 오류가 나고, 다음 호출에서 다시 시도한다. (Task 7)

## 파일 구성

```
pyproject.toml
src/wasm_pyshake/
  __init__.py      entry만 내보낸다
  entry.py         @entry, 진입 함수 찾기
  inputs.py        전략에서 입력 뽑기, 바이트 변환
  shake.py         닿는 파이썬 코드 찾기 (gh-space-shooter에서 가져옴)
  bundle.py        app.bin, full.bin, 블룸 필터
  toolchain.py     내려받기, host 파이썬, Emscripten
  recipes/__init__.py, cpython.py, pillow.py
  link.py          C 모듈 고르기, 링크
  runtime/main.c, hooks.c, python.js, node.js
  fuzz.py          커버리지 기반 입력 찾기
  blocks.py        블록 계측과 제거
  data.py          쓰지 않는 데이터 제거
  verify.py        비교, 확률 추정
  report.py        report.json, report.txt
  build.py         단계 연결과 반복
  cli.py
tests/             모듈마다 test_*.py, tests/js/*.test.js
examples/hello/    순수 파이썬
examples/space_shooter/   gh-space-shooter 어댑터
```

---

### Task 1: 목록 없는 빌드의 크기 재기 (관문, 완료)

버리는 실험이다. 코드는 스크래치 폴더에 두고 결과만 커밋한다.

**Files:**
- Create: `docs/experiments/2026-12-30-no-lists.md`

**Interfaces:**
- Produces: 항목별 크기 표. Task 9의 대상 순서를 정한다.

- [ ] **Step 1:** `gh-space-shooter/web`을 스크래치에 복사하고, 아래 묶음마다 끄는 스위치를 환경 변수로 넣는다.

| 묶음 | 내용 |
|---|---|
| `PYCUTS` | `cuts.txt`, `bundle.py`의 `EDITS`, `UNUSED_SPECIAL_METHODS` |
| `STANDINS` | `src/stand_ins/` 8개 |
| `CCUTS` | `c-cuts.txt` (`emscripten_syscalls.c`처럼 없으면 링크가 안 되는 것은 남기고 문서에 적는다) |
| `TABLES` | C 이름 테이블, `drop_file_types`, builtin/sys 항목 |
| `MODES` | Pillow 픽셀 형식 행 |
| `UNICODE` | 유니코드 표 |
| `GCHOOKS` | `tp_traverse`/`tp_clear` 제거 |
| `FONT` | 글꼴 줄이기 |

- [ ] **Step 2:** 모두 끈 빌드를 만들고 기존 프로필(`svg:60 gif:6 webp:6`)로 나눈다. `REFERENCE_PYTHON`을 주고 `node --test test/runtime.test.js`를 돌린다. 기대: 비교 테스트 통과.
- [ ] **Step 3:** 모두 끈 상태에서 묶음 하나씩만 켠 빌드 8개를 만들고 `runtime.wasm`, `rare.wasm`, `app.bin`의 gzip 크기를 잰다. 작업 폴더의 `cpython-*`, `emsdk-*`, `host`는 심볼릭 링크로 같이 쓰고, 동시에 2개까지만 빌드한다.
- [ ] **Step 4:** 기준(605,211바이트 + JS 5,610바이트), 모두 끈 크기, 묶음별 차이를 문서에 표로 적는다. 가장 큰 항목부터 일반적인 방법이 있는지 한 줄씩 적는다.
- [ ] **Step 5:** 커밋하고 푸시한 뒤 **멈추고 사용자에게 보고한다.** 모두 끈 크기로 620KB가 어려워 보이면 목표를 다시 상의한다. 답을 받은 뒤 Task 2로 간다.

---

### Task 2: 진입 함수와 입력

**Files:**
- Create: `pyproject.toml`, `src/wasm_pyshake/{__init__,entry,inputs}.py`, `examples/hello/app.py`
- Test: `tests/test_entry.py`, `tests/test_inputs.py`

**Interfaces:**
- Produces:
  - `entry(**strategies: SearchStrategy) -> Callable[[F], F]`: 함수를 그대로 돌려주고 `__wasm_pyshake__`에 전략을 붙인다.
  - `load_entry(target: str, paths: list[Path]) -> Entry`; `Entry(module: str, name: str, function: Callable, strategies: dict)`
  - `Sampler(entry: Entry)`; `.from_bytes(data: bytes) -> dict | None`; `.independent(seed: int) -> Iterator[dict]`; `.exhaustive(limit: int) -> list[dict] | None`(전부 못 보면 None); `.covering(limit: int, seed: int) -> list[dict]`(유한한 인자의 모든 조합, 나머지는 뽑음)
  - `encode(kwargs: dict) -> bytes` (`marshal.dumps(kwargs, 2)`), `decode(data: bytes) -> dict`

- [ ] **Step 1: 실패하는 테스트**

```python
def test_entry_leaves_function_callable():
    assert hello.greet(name="a", times=2) == "aa"

def test_entry_rejects_strategy_for_unknown_parameter():
    with pytest.raises(TypeError, match="colour"):
        entry(colour=st.text())(lambda name: name)

def test_load_entry_explains_missing_decorator(tmp_path):
    with pytest.raises(SystemExit, match="@entry"):
        load_entry("plain:function", [tmp_path_with_plain_module])

def test_independent_samples_repeat_for_a_seed_and_differ_between_seeds():
    take = lambda seed: list(islice(Sampler(ENTRY).independent(seed), 20))
    assert take(1) == take(1) != take(2)

@pytest.mark.parametrize("strategies, count", [
    ({"f": st.sampled_from("abc"), "n": st.integers(0, 4)}, 15),
    ({"x": st.none() | st.integers(0, 99), "b": st.booleans()}, 202),
    ({"x": st.lists(st.integers(0, 3), max_size=3)}, 85),
    ({"x": st.integers(0, 99).filter(lambda x: x % 2 == 0)}, 50),
    ({"x": st.integers(0, 9) | st.integers(5, 14)}, 15),
])
def test_exhaustive_lists_every_input_once(strategies, count): ...

def test_exhaustive_gives_up_on_unbounded_or_large_input():
    # st.integers()와, 한도 1,000에서 st.integers(0, 1000)은 None

def test_covering_has_every_combination_of_finite_arguments():
    # 형식 3개 x 방식 3개 x st.text(): 9조합이 모두 있다

def test_encode_rejects_what_marshal_cannot_carry():
    with pytest.raises(TypeError, match="Path"):
        encode({"x": Path("a")})
```

- [ ] **Step 2:** `uv run pytest tests/test_entry.py tests/test_inputs.py -v` → 모듈이 없어 실패.
- [ ] **Step 3:** 구현한다. `encode`는 None, bool, int, float, str, bytes, list, tuple, dict만 받고, 아니면 값의 타입 이름을 적은 `TypeError`를 낸다.
- [ ] **Step 4:** 같은 명령 → 통과.
- [ ] **Step 5:** 커밋 `Add the entry decorator and input sampling`.

---

### Task 3: 파이썬 정리와 번들

**Files:**
- Create: `src/wasm_pyshake/{shake,bundle}.py`
- Test: `tests/test_shake.py`, `tests/test_bundle.py`

**Interfaces:**
- Consumes: `Entry`
- Produces:
  - `shake(entry: Entry, sources: dict[str, str], packages: set[str], c_modules: dict[str, set[str]]) -> Shaken`; `Shaken(modules: dict[str, ast.Module], c_modules: set[str], removed: set[str], reflection: list[str])`. `reflection`은 `"모듈:줄"`이다.
  - `write_bundle(modules, packages, path) -> None`: gh-space-shooter `main.c`가 읽는 형식 그대로.
  - `bloom(names: set[str]) -> bytes`: 앞 4바이트는 비트 수(리틀 엔디언), 해시는 FNV-1a 32비트 두 개로 만든 7개. `bloom_has(filter: bytes, name: str) -> bool`

- [ ] **Step 1:** gh-space-shooter의 `shake.py`와 `bundle.py`를 가져오고, 첫 커밋에 출처를 적는다. `cut`, `UNUSED_SPECIAL_METHODS`, `EDITS`, `DYNAMIC_NAMES`, `ABSENT`, 글꼴 처리를 지운다. 없는 모듈은 `c_modules`와 `sources`에 없다는 것으로 판단한다.
- [ ] **Step 2: 실패하는 테스트.** `run_shaken(source, call)` 도우미는 정리한 코드를 하위 프로세스에서 실행한다.

```python
def test_drops_unreachable_function():          # removed에 "unused"가 있다
def test_drops_entry_decorator_and_its_import(): # 결과에 hypothesis, wasm_pyshake가 없다
def test_keeps_repr_used_by_format():            # f"{x!r}" 결과가 원본과 같다
def test_keeps_asserts():                        # assert 실패가 그대로 AssertionError
def test_keeps_docstrings_when_doc_is_read():    # __doc__을 쓰는 프로그램에서만 남는다
def test_dataclass_and_namedtuple_results_match():
def test_unsupported_dataclass_is_left_unchanged():
def test_reports_reflection():                   # vars(x)의 "모듈:줄"
def test_bloom_has_every_removed_name():         # 뺀 이름은 모두 True
def test_bloom_false_positives_below_two_percent(): # 없는 이름 10,000개
@pytest.mark.parametrize("text", ["한글", "ÿĀ", "😀", "\ud800"])
def test_text_functions_match(text):             # upper, isalpha, repr 결과가 원본과 같다
```

- [ ] **Step 3:** `uv run pytest tests/test_shake.py tests/test_bundle.py -v` → 실패.
- [ ] **Step 4:** 구현한다. docstring은 닿는 코드가 `__doc__`을 읽지 않을 때만 뺀다. `compile(optimize=0)`을 쓰고 docstring은 AST에서 뺀다. 줄 번호는 지금처럼 뺀다.
- [ ] **Step 5:** 같은 명령 → 통과. 커밋 `Keep only the reachable Python code`.

---

### Task 4: 툴체인과 줄이지 않은 wasm

**Files:**
- Create: `src/wasm_pyshake/{toolchain,link}.py`, `src/wasm_pyshake/recipes/{__init__,cpython}.py`, `src/wasm_pyshake/runtime/{main.c,python.js,node.js}`
- Test: `tests/test_link.py`, `tests/js/marshal.test.js`, `tests/test_whole.py`(slow)

**Interfaces:**
- Consumes: `Shaken`, `write_bundle`, `encode`
- Produces:
  - `Toolchain(work: Path)`; `.fetch(name, sha256, url) -> Path`; `.host_python -> Path`; `.run(*args, log: str) -> None`(실패할 때만 로그 끝 40줄 출력)
  - `Recipe(name: str, modules: dict[str, str], compile: Callable[[Toolchain, Path], list[Path]])`. `modules`는 import 이름에서 `PyInit_*` 이름으로.
  - `select_c_modules(shaken: Shaken, setup: str) -> set[str]`: `Setup.stdlib.in`의 모듈 중 쓰는 것
  - `link(toolchain, archives, modules, out: Path) -> Path`: `whole.wasm`
  - C: `start_python(bundle) -> int`, `call(data, size) -> Py_ssize_t`, `result_data()`, `release_result()`
  - JS: `startPython(createModule, files) -> {call(kwargs), callRaw(bytes)}`. `str` 결과는 문자열, `bytes`는 `Uint8Array`.

- [ ] **Step 1: 실패하는 테스트**

```python
def test_c_modules_come_from_the_program():      # math만 쓰면 _csv, _sqlite3이 빠진다
@pytest.mark.slow
def test_hello_matches_python():                 # 독립 표본 50개의 callRaw 결과가 같다
@pytest.mark.slow
def test_exception_reaches_js_and_next_call_works(): # /ValueError: bad name/, 다음 호출 정상
```

```js
test("encodes like marshal.dumps version 2", ...)  // null, true, 1, 2**40, 1.5, "한글", [], {}: 파이썬이 만든 바이트와 같다
test("rejects a value it cannot send", ...)        // undefined, 함수: 경로를 적은 TypeError
```

- [ ] **Step 2:** `uv run pytest -m "not slow"`와 `node --test tests/js/*.test.js` → 실패.
- [ ] **Step 3:** 구현한다. `build.sh`, `main.c`, `python.js`, `node.js`를 바탕으로 하되 앱 이름과 `web_render`를 없앤다. JS에서 정수인 수는 파이썬 `int`가 되고, README에 적는다. 외부 라이브러리가 필요한데 레시피가 없는 C 모듈은 빌드 끝에 이름을 알린다.
- [ ] **Step 4:** 두 명령과 `uv run pytest -m slow tests/test_whole.py -v` → 통과.
- [ ] **Step 5:** 커밋 `Build and run a whole WebAssembly Python`.

---

### Task 5: Pillow 레시피와 gh-space-shooter 예제

**Files:**
- Create: `src/wasm_pyshake/recipes/pillow.py`, `src/wasm_pyshake/recipes/freetype/`(설정 헤더), `examples/space_shooter/{app,compare}.py`
- Test: `tests/test_pillow.py`(slow)

**Interfaces:**
- Consumes: `Recipe`, `link`
- Produces: `PILLOW: Recipe`; `examples/space_shooter/app.py`의 `render(data, strategy, format, seed)`

- [ ] **Step 1: 실패하는 테스트.** 전략은 형식 3개, 이동 전략 3개, `seed` 0~2**32-1, 그래프이다. 그래프는 주 수를 `st.just(52) | st.integers(1, 52)`로, 날짜 값을 시드와 조용한 날의 비율로 만든다(긴 리스트를 직접 뽑으면 짧은 쪽으로 치우친다).

```python
@pytest.mark.slow
@pytest.mark.parametrize("format", ["svg", "gif", "webp"])
def test_space_shooter_matches_python(format):   # compare.py의 기준으로 비교
```

- [ ] **Step 2:** `uv run pytest -m slow tests/test_pillow.py -v` → 실패.
- [ ] **Step 3:** 구현한다. 호출 인자 수를 맞추는 `MISSING_ARGUMENT` 수정은 빌드에 필요하므로 레시피에 둔다. 픽셀 형식과 테이블은 줄이지 않는다. gh-space-shooter 소스는 `SPACE_SHOOTER_SRC`로 받는다.
- [ ] **Step 4:** 같은 명령 → 통과. 커밋 `Add the Pillow recipe and the space shooter example`.

---

### Task 6: 퍼징과 비교

**Files:**
- Create: `src/wasm_pyshake/{fuzz,verify}.py`
- Test: `tests/test_fuzz.py`, `tests/test_verify.py`

**Interfaces:**
- Consumes: `Sampler`, `encode`
- Produces:
  - `Coverage(reached: set[str], unreached: set[str])`. 항목은 `"py:모듈:줄:방향"`이나 `"wasm:번호"`
  - `explore(entry: Entry, seconds: float, seed: int, saved: list[dict], wasm_coverage: Callable[[bytes], set[str]] | None) -> tuple[list[dict], Coverage]`: 새 분기나 새 wasm 블록을 연 입력만. `wasm_coverage`는 Task 7이 준다
  - `Outcome(result: bytes | str | None, error: str | None, full: bool)`
  - `check(entry, run: Callable[[list[bytes]], list[Outcome]], inputs, compare) -> list[Failure]`; `Failure(kwargs: dict, reason: str)`
  - `upper_bound(failures: int, trials: int) -> float`: 95% 단측 Clopper-Pearson
  - `minimize(entry, failing: Callable[[dict], bool], kwargs: dict) -> dict`
  - `Corpus(folder: Path)`; `.load() -> list[dict]`; `.add(kwargs) -> None`

- [ ] **Step 1: 실패하는 테스트**

```python
def test_explore_tries_boundary_values():     # 정수 범위의 양 끝, 2**15, 2**30, 빈 값
def test_explore_reaches_nested_branch():   # if a == 3: if len(b) > 5: 두 분기를 10초 안에
def test_explore_keeps_input_that_only_opens_a_wasm_block():  # 가짜 wasm_coverage
def test_explore_uses_kept_inputs_as_seeds():   # 세 단계로 겹친 비교를 단계마다 이어서 연다
def test_unreached_branches_are_listed():       # 닿을 수 없는 분기가 unreached에 있다
def test_upper_bound_without_failures():
    assert upper_bound(0, 300) == pytest.approx(0.00994, abs=1e-4)
def test_upper_bound_with_all_failures():
    assert upper_bound(5, 5) == 1.0
def test_nondeterministic_entry_is_explained():
    with pytest.raises(SystemExit, match="seed"): ...   # time.time_ns()를 돌려주는 진입 함수
def test_same_exception_on_both_sides_is_no_failure():
def test_minimize_returns_small_failing_input():        # x > 100에서 실패 → 101
def test_corpus_round_trip():                           # float, bytes, 이모지
```

- [ ] **Step 2:** `uv run pytest tests/test_fuzz.py tests/test_verify.py -v` → 실패.
- [ ] **Step 3:** 구현한다. 새 분기는 `sys.monitoring`의 `BRANCH_LEFT`/`BRANCH_RIGHT`로 앱과 패키지 코드에서 잰다. 입력은 `fuzz_one_input`에 줄 바이트를 바꾸고, 자르고, 이어 붙여 만든다. 최소화는 `hypothesis.find`를 쓴다. 비결정성은 비교 전에 일반 파이썬으로 입력 5개를 각각 새 프로세스에서 두 번 실행해 확인한다.
- [ ] **Step 4:** 같은 명령 → 통과. 커밋 `Find inputs by coverage and compare results`.

---

### Task 7: 블록 제거와 되돌아가기

[실험](../../experiments/2026-12-31-blocks.md)의 `cov.mjs`와 `reach2.py`가 출발점이다.

**Files:**
- Create: `src/wasm_pyshake/{blocks,data}.py`, `src/wasm_pyshake/runtime/hooks.c`
- Modify: `src/wasm_pyshake/shake.py`, `src/wasm_pyshake/runtime/{main.c,python.js,node.js}`, `src/wasm_pyshake/recipes/cpython.py`
- Test: `tests/test_blocks.py`, `tests/test_data.py`, `tests/test_strip.py`(slow), `tests/js/fallback.test.js`

**Interfaces:**
- Consumes: `whole.wasm`, `bloom`, `Outcome`, `Shaken`
- Produces:
  - `instrument(wasm: bytes) -> bytes`: 두 번째 메모리 `cov`에 표시. `owners(wasm: bytes) -> list[int]`: 지점마다 함수 번호
  - `strip_blocks(wasm: bytes, kept: bytes) -> bytes`
  - `insure(owners, first: bytes, all: bytes, limit: int = 150) -> bytes`: 늦게 새 블록이 열린 함수와, 안 쓴 블록이 `limit`개 이하인 함수를 통째로 남긴 표시
  - `strip_data(wasm: bytes, relocations) -> bytes`
  - `empty_unused(entry, ran: set[tuple[str, str, int]]) -> Shaken`: 실행되지 않은 파이썬 함수를 비우고 다시 정리
  - `WasmCoverage(whole: Path)`; `__call__(data: bytes) -> set[str]`: 이 입력이 처음 연 블록
  - `files` 객체: `{instantiate(imports), app(), full(): Promise<{module, app}>, names()}`
  - C: `int pyshake_missing(PyObject *name)`

- [ ] **Step 1: 실패하는 테스트**

```python
@pytest.mark.parametrize("wat", CASES)  # if/else, loop, br_if, br_table, try/catch, 여러 값을 돌려주는 블록
def test_strip_keeps_behaviour_of_measured_inputs(wat): ...
def test_strip_traps_on_an_unmeasured_branch():
def test_same_input_covers_the_same_blocks_in_two_processes():
def test_data_keeps_pointer_packed_in_i64_and_pointer_before_a_table():
def test_equal_functions_in_two_classes_are_told_apart():  # 두 NamedTuple의 _replace
def test_unstarted_generator_counts_as_used():
@pytest.mark.slow
@pytest.mark.parametrize("case", ["branch", "getattr", "swallowed", "hasattr", "import"])
def test_missing_code_reruns_with_the_full_build(case):    # 결과가 같고 outcome.full
def test_strip_mode_names_the_missing_function():
def test_loops_do_not_pile_up():     # 순환 1MB를 만드는 호출 500번에도 메모리가 그대로
def test_calls_do_not_see_each_other():  # 모듈 변수를 1씩 늘려 돌려주면 늘 1
```

```js
test("a failed download of the full build is reported and retried", ...)
```

- [ ] **Step 2:** 실행 → 실패.
- [ ] **Step 3:** 구현한다.
  - 훅은 `builtin_getattr`, `builtin_hasattr`, `find_frozen`의 실패 경로 세 곳에만 넣는다. 전체 빌드에서는 필터를 비운다.
  - 데이터는 `--emit-relocs`의 재배치 정보로 참조를 찾는다. 상수로 어림하지 않는다.
  - 파이썬 함수는 모듈, 함수 이름, 줄 번호로 맞추고, 제너레이터와 코루틴은 늘 남긴다. 기록은 인터프리터 시작부터 한다.
  - 완전 제거 모드는 함수 이름을 `names.json`에 쓰고 오류가 날 때만 읽는다. 전체 빌드는 만들지 않는다.
- [ ] **Step 4:** 실행 → 통과. 커밋 `Leave out unexecuted blocks and rerun with the full build`.

---

### Task 8: 빌드 명령과 보고서

**Files:**
- Create: `src/wasm_pyshake/{build,report,cli}.py`, `README.md` 갱신, `.github/workflows/test.yml`
- Test: `tests/test_build.py`, `tests/test_report.py`

**Interfaces:**
- Consumes: 앞의 모든 단계
- Produces: `wasm-pyshake build MODULE:FUNCTION --path DIR --package NAME --out DIR [--mode safe|strip] [--fuzz-seconds 60] [--samples 300] [--exhaustive-limit 10000] [--rounds 5] [--corpus DIR]`

- [ ] **Step 1: 실패하는 테스트.** 빌드 단계는 가짜로 바꿔 반복만 시험한다.

```python
def test_input_that_needed_the_full_build_joins_next_measurement():
def test_guided_inputs_are_compared_but_not_counted():  # 비교는 하고, 확률의 n에는 넣지 않는다
def test_each_round_draws_new_samples():        # 확률은 되살린 뒤의 새 표본으로만 계산
def test_wrong_result_fails_the_build():        # 종료 코드 1, 최소화한 입력이 corpus에 남는다
def test_finite_input_is_checked_completely():  # 보고서에 "15개 입력 모두 확인", 확률 상한 없음
def test_strip_mode_fails_when_samples_need_removed_code():
def test_report_has_sizes_bound_and_warning():  # gzip 크기, 상한, 커버리지와 닿지 못한 분기, "퍼징은 증명이 아니다", reflection 위치
```

- [ ] **Step 2:** `uv run pytest tests/test_build.py tests/test_report.py -v` → 실패.
- [ ] **Step 3:** 구현한다. 입력이 유한하면 전수를 측정하고 전수를 검사하며, 한 바퀴로 끝난다. 아니면 한 바퀴는 측정(저장한 입력 + `covering` 결과 + `explore` 결과 + 독립 표본) → 제거 → `explore`가 새 시드로 찾은 입력과 새 시드의 독립 표본으로 검사다. 확률은 독립 표본으로만 센다. 추가 파일이 필요했던 입력을 저장하고, 없거나 `--rounds`에 닿으면 끝낸다. 되살리는 데는 다시 링크하지 않고 제거만 다시 한다. 파이썬 이름이 필요했던 입력은 그 이름을 정리의 시작점에 더해 번들도 다시 만든다.
- [ ] **Step 4:** 실행 → 통과. `examples/hello`를 실제로 빌드해 끝까지 도는지 본다.
- [ ] **Step 5:** README에 사용법, 두 모드, 제한(상태에 기대지 않는 진입 함수, JS 정수, 반사 코드, `None`이 되는 docstring, 증명이 아님)을 적는다. CI는 빠른 테스트만 돌린다. 커밋 `Add the build command and its report`.

---

### Task 9: 크기 목표와 비교

**Files:**
- Create: `docs/experiments/space-shooter.md`
- Test: `tests/test_acceptance.py`(slow)

- [ ] **Step 1: 테스트**

```python
@pytest.mark.slow
def test_space_shooter_is_small_and_correct():
    # 새 시드의 독립 표본 SVG 200, GIF 10, WebP 10이 모두 맞다
    assert report.first_download <= 620_000
```

- [ ] **Step 2:** 실행하고 크기와 확률 상한을 문서에 적는다.
- [ ] **Step 3:** 620KB를 넘으면 Task 1의 표와 이번 크기로 항목별 초과분을 적고, 각각에 쓸 일반적인 방법과 예상 이득을 붙여 **사용자에게 보고한다**. 크기를 줄이는 방법은 여기서 따로 계획한다. 숫자를 맞추려고 목록을 다시 넣지 않는다.
- [ ] **Step 4:** 커밋 `Measure the space shooter example`.
