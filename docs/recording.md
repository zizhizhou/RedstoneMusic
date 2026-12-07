# 录制原版 Java 客户端

首次使用建议先录仓库的木槌与簧片示例。只需要试听或手里已经有两端同步音的 WAV 时，可以直接使用 [README 的手动录制和混音步骤](../README.md#在游戏里录制并合轨)。

## 准备启动参数

`capture` 使用本机已经安装并成功启动过的 **原版 Java 26.3**。从启动器提供的启动命令或 Java 参数文件中，把下面这些参数放进本机的 `vanilla.local.args`。文件使用 UTF-8，每行放**一个参数**。像 `-cp` 和它的值要分开两行。带空格的整行可以用一对双引号包起来。

| 从原启动命令中取哪一项 | 文件里如何填写 |
| --- | --- |
| 原生库目录 | 一行完整的 `-Djava.library.path=…` |
| 客户端类路径 | 一行 `-cp`，下一行是**完整**类路径，含游戏 JAR 和相应版本的库。Windows 用分号，其他系统用冒号 |
| 客户端入口 | 一行 `net.minecraft.client.main.Main` |
| 资源 | `--assetsDir` 和对应的路径各一行，`--assetIndex` 和对应的索引各一行 |
| 游戏与用户参数 | 从该次启动保留 `--version`、`--username`、`--uuid`、`--accessToken` 等客户端实际使用的参数及其值 |

Java 可执行文件本身由 `--jdk` 指定。建议填写绝对路径，相对路径以参数文件所在的目录为准。启动参数只在自己的电脑使用；`*.local.args` 已列入 Git 忽略项。如果启动器没有提供这些信息，用已有启动器手动录制同一份世界也能合轨。

## 自动录制

```powershell
redstone-music capture performance takes --launch vanilla.local.args --jdk "D:/Java/jdk-25"
redstone-music mix performance takes final-audio
```

录制器用该 JDK 编译仓库附带的 Java 助手，将每个声部世界复制到一个临时游戏目录。助手进入该副本，设置计划内的 TPS，等待区块准备好，再触发两条红石时钟。乐曲由实体线路触发；开始和结束的同步音单独播放，合轨时会裁掉。游戏里的一次起音通常触发左右两个音符盒，录制器会核对发声回调数量。

每录完一个声部就保存 `takes/<声部>.wav`。同目录的 `<声部>-events.csv` 记录实际发声的方块位置、音色和调音值，录制器会逐项对照计划，并核验两端同步音。遇到客户端异常或该遍校验失败时，会用新副本重试一次。已经完成的 WAV 会保留。若中途退出，可以用 `--take reed` 单独录尚未完成的声部。取音设备使用 OpenAL Soft 的 Wave 后端，录制时可能听不到扬声器播放。[OpenAL Soft 的设备和 Wave 输出配置](https://github.com/kcat/openal-soft/blob/master/alsoftrc.sample)

也可以只借用取音设备，让自己的启动器负责启动、自己按游戏里的开始按钮。以下命令假设你已经把声部世界复制到该实例。把 `java` 及其后面的参数换成实际会等待游戏退出的启动命令。

```powershell
redstone-music record performance mallet takes -- java "@my-full-game-arguments.txt"
```

## 核对与排错

- **录到了几秒空白或没有 WAV**　查看对应声部的客户端日志和 OpenAL 日志。客户端应使用 `Wave File Writer`，游戏必须真正退出后 WAV 的长度才会写完整。使用会立即脱离的图形启动器时，可改用 `capture` 或用平时的录音软件录制。
- **找不到同步音**　原始 WAV 需要包含两声同步音。手动录制时保留主音量，确认世界自带的声音资源包已加载，并从按按钮之前开始录。一个 WAV 只录一遍演奏。
- **两声同步音的间距不符**　检查实际 TPS、是否暂停过和电脑是否能持续运行该世界。混音会用两个标记修正小幅线性漂移；短时卡顿仍能改变局部节奏。间距偏差超过 40 ms 与全段 0.5% 中的较大值时，会指出该轨并停止合轨。
- **音头准确，某些音依旧偏短**　按该声部 CSV 的 `gate_error_ms` 查找音符。正值表示选中的采样在该音高上的持音偏长，负值表示偏短。优先为误差集中的音区补一条不同持音长度的采样，然后重新构建。
- **需要复核强弱**　CSV 的 `target_gain` 是 MIDI 起音力度目标，`onset_gain_estimate` 是放置后估计的起音增益。长音播放过程中玩家在移动，最终响度以游戏实录和单轨 FLAC 为准。
