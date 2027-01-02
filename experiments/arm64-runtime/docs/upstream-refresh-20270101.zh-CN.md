# ARM64 上游同步记录 · 2027-01-01

本地源码基线为 `137e8910`，对应公开提交 `8e68c564`。本次按提交移植到实际参与 ARM64 编译的 vendor 目录。未移动子模块指针，未发布或替换应用。

## 已移植的改动

以下四项来自 [Wooloomooloo2/bloodborne_mac_port](https://github.com/Wooloomooloo2/bloodborne_mac_port)。

| 上游提交 | 本地适配 |
| --- | --- |
| [9eb3c61](https://github.com/Wooloomooloo2/bloodborne_mac_port/commit/9eb3c610e30f0248754840eaaf39b9ff83ce98ef) | 用按起始地址排序的半开区间跟踪 GPU 写入和映射。本地 Metal 同一渲染通道的读写冲突检查也使用这套区间。保留原锁、读陷阱快照比较和提交时交换。 |
| [16859f3](https://github.com/Wooloomooloo2/bloodborne_mac_port/commit/16859f329d6adc78cdd060e2e145316202db0c66) | 描述符必须完整落在当前绘制快照内，按字节复制非对齐数据。本地拆分读取按实际选取的字检查，保留立即数及 4 字和 8 字两种纹理格式。 |
| [31ee63e](https://github.com/Wooloomooloo2/bloodborne_mac_port/commit/31ee63e359b70ac8b01389f164e374067a33c4f5) | THD 每个套接字最多保留 256 个未读数据包，队满先丢最旧包。每个端口最多保留 1024 个来源，超限先清过期记录。 |
| [30974a5](https://github.com/Wooloomooloo2/bloodborne_mac_port/commit/30974a5c10407fdd8412a22af89bfeb5ab0cfa7d) | shadNet 按剩余字节数检查回复字段，保留原有空结果约定。这是另一条网络路径，不能据此判断 THD 登录状态。 |

联网差异同步收录于 [MAC-CHANGES.patch](../vendor/bbnet/MAC-CHANGES.patch)。[UPSTREAM.json](../vendor/bbnet/UPSTREAM.json) 仍记录原始输入。Metal 构建测试清单补记本地提交 `06304cef` 新增的渲染目标覆盖测试，原始来源摘要不变。

## 已验证范围

- 同一 Apple Silicon 主机和 Apple Clang 21，原版运行上游区间测试 5 项中失败 4 项，移植后全部通过。另测本地快照比较、交换和清空。两份原生测试均启用未定义行为检测。
- 隔离编译 ARM64 渲染器、管线和模块准备工具、布局工具及 bbnet。真实 Metal 设备使用合成数据，覆盖纹理视图、回收开关、地址别名和已覆盖渲染目标共 5 组。
- 106 项自动化测试通过。联网测试只使用本地构造的数据。未启动游戏、实测多人联机或测量帧率。尚不能将历史 GPU 故障归因于上述问题。

## 复测入口

从 `experiments/arm64-runtime/tests` 运行以下测试。两份原生用例使用 ARM64 渲染器生成的 `compile_commands.json` 中 `rasterizer_core.cpp` 的编译选项，替换输入、输出，移除 `-c`，追加 `-UNDEBUG -O1 -fsanitize=undefined -fno-sanitize-recover=all` 后分别编译执行 `test_metal_range_set.cpp` 和 `test_metal_descriptor_bounds.cpp`。

```sh
python3.11 -B -m unittest -v test_upstream_net_limits test_upstream_cache_prs test_upstream_texture_extents test_upstream_fex_guest_loads test_metal_build_source_closure test_qa_launch_clone test_qa_launch_conditions test_qa_launch_namespace test_qa_memory_policy
```

真实设备测试入口为 `texture-cache-views-test`，使用准入的独立 QA 数据目录。分别运行 `overwritten-target`、`released-storage`、`released-storage-off`、`released-storage-alias` 和默认模式。

## 暂缓的改动

- [Metal 绘制合批](https://github.com/Wooloomooloo2/bloodborne_mac_port/commit/eb58b5ece387ae77d28ab4146d039ca752b1899e) 依赖上游的延迟绘制队列和屏障顺序。本地走独立的渲染记录路径，需先实测画面及帧时间。
- [shadPS4 采样器扩容](https://github.com/shadps4-emu/shadPS4/pull/5888) 同时修改元数据版本，本地没有确认容量不足。保留缓存协议和容量。
- [FEX VEX 表调整](https://github.com/FEX-Emu/FEX/commit/58042649e2ac118ee8f417c8e564e704047708fc) 涉及解码表与分发索引联动，当前缺少本项目受益的证据。保留 Darwin 分支。
- [Supermedo 服务选择调整](https://github.com/Supermedo/bloodborne_pc/commit/c4425cd0929bee02027f1cd34c9276de882ae279) 是其启动器的产品选择。保留现有 THD 服务和账户。新版握手、来源限制和重连逻辑需跨客户端实测后再决定。
