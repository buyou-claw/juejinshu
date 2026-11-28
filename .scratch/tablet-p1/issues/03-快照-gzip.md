# 03: `/api/snapshot` 支持 gzip

**What to build:** 浏览器带 `Accept-Encoding: gzip` 时，`/api/snapshot` 回 gzip 过的 JSON 并带 `Content-Encoding: gzip`；不带时行为与今天完全一致。用标准库，不引第三方。

**Blocked by:** 02

**Status:** ready-for-agent

- [ ] 带 `Accept-Encoding: gzip` 请求：响应头有 `Content-Encoding: gzip`，解压后 JSON 与未压缩版逐字节相等
- [ ] 不带该头：响应无 `Content-Encoding`，字节数与改动前相同（回归）
- [ ] `/api/health` 与静态文件不压缩（保持简单；静态文件本来就走浏览器缓存）
- [ ] 同一局同一帧：`gzip_bytes / raw_bytes <= 0.20`，且 gzip 后绝对体积 ≤100 KiB（最长训练态）
- [ ] 响应带 `Vary: Accept-Encoding`，避免中间层缓存串味
- [ ] 单帧服务耗时不因压缩而明显变差：同机 20 次采样，p95 增量 ≤15 ms
- [ ] 平板真机（可后置）打开训练屏不掉帧；PC 端 `accept_v0` 39 步全绿

## 判据的写法要求

「压缩正确」以解压后的字节相等为准，不以 JSON `==` 为准（浮点表示差异会被 `==` 吃掉）；体积比要用同一帧分别取两种编码来算。
