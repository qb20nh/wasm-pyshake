# gh-space-shooter를 툴로 빌드한 결과

명령: `wasm-pyshake build shooter_app:render --path examples/space_shooter --path <gh-space-shooter>/src --package PIL --compare compare:same --fuzz-seconds 40 --samples 40 --rounds 2`

| 파일 (gzip -9) | 바이트 |
|---|---:|
| `runtime.wasm` | 367,717 |
| `app.bin` | 148,630 |
| `runtime.mjs` | 7,373 |
| `python.js` | 1,543 |
| `instance.js` | 1,608 |
| `marshal.js` | 1,355 |
| `full.wasm` | 2,775,173 |
| `full.bin` | 3,409,873 |
| **처음 받는 크기** | **528,226** |
| 사람이 만든 목록을 쓰는 배포본 | 610,821 |

- 측정한 입력 113개, 바퀴 2번.
- 마지막 검사: 새 무작위 입력 40개와 고른 입력 21개의 결과가 모두 맞았다. GIF와 SVG는 바이트, WebP는 픽셀로 비교했다.
- 무작위 입력 중 전체 빌드가 필요했던 것은 1개다. 95% 신뢰 상한은 11.3%다.
- 모든 빌드는 wasmshake의 검사기로 "멈추거나 같은 결과"임을 확인한다. 데이터 제거와 그 뒤의 최적화는 이 증명에 들어가지 않는다.

## 찾은 문제

- **32비트에서 달라지는 결과.** `output/_svg_timeline_encoder.py` 206번째 줄이 `set`을 그대로 돌아, 가장 흔한 색이 동점이면 웹과 명령줄의 SVG가 달라진다(그림은 같고 바이트가 다르다). 아무것도 빼지 않은 WebAssembly 빌드도 같은 결과를 내므로 이 툴 때문이 아니다. 위의 결과는 그 줄을 `sorted(...)`로 고친 사본으로 얻었다. 원래 저장소는 고치지 않았다.
- 표본이 40개뿐이라 확률의 상한이 높다. 공개하기 전에는 `--samples`를 늘려 다시 빌드한다.
