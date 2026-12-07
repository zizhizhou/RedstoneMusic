# RedstoneMusic

可独立上传 GitHub 的源码和使用说明在 [midi-world](midi-world/README.md)。从一份 MIDI 即可生成 Minecraft Java 26.3 的实体红石音乐世界。

## 本地分轨录制工程

把一首 MIDI 做成可以在 **Minecraft Java 26.3** 里演奏和录音的红石音乐。每个声部有自己的世界和资源包，从乐曲零点连续演奏到结尾。录制器取得游戏实际输出的声音，最后把各轨对齐，导出立体声 FLAC。

示例用同一个原版音符盒槽位，在两个世界分别演奏木槌和簧片。6 个木槌音、4 个簧片音，中途变速，全部由红石触发。[试听游戏实录，约 3.86 秒](examples/demo-mix.flac)

## 跑通第一首曲子

需要 Python 3.9 或更高版本。制作资源包和计算误差可以单独进行。生成可玩的世界需要一份已经保存并退出的原版 Java 26.3 世界，自动录音还需要本机能够正常启动这个版本和相应的 JDK。本项目在 Windows、JDK 25 和 26.3 客户端完成了实录验证。

在仓库根目录执行以下命令。Windows PowerShell 可以这样创建环境。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
redstone-music demo my-song
redstone-music inspect my-song/demo.mid
redstone-music build my-song/project.json performance --template "D:/Minecraft/saves/Blank26"
```

macOS 和 Linux 可用 `source .venv/bin/activate` 激活环境。模板路径换成本机的存档目录。工具从中读取版本、生成器和游戏规则，在新的输出目录里写入电路。省略 `--template` 可以先检查配器、音域和误差。每次构建使用新的输出目录。

| 输出 | 用途 |
| --- | --- |
| `performance/worlds/<声部>/` | 单独可玩的世界，已经内嵌该声部的资源包 |
| `performance/packs/<声部>.zip` | 可以单独安装、查看或调整的声音资源包 |
| `performance/<声部>.csv` | 每个音的谱面时间、游戏刻、采样槽、调音档、空间位置与误差 |
| `performance/performance.json` | 全曲共用的时钟、导出长度、各声部音数和误差摘要 |
| `performance/sync_start.ogg`、`sync_end.ogg` | 录音开头、结尾的对齐信号 |

新计划支持 20–120 的整数 TPS，默认和本项目实录验证使用的值都是 96。要保持原曲速度，修改 TPS 后需要重新构建电路，并用相同 TPS 录制。

## 给自己的 MIDI 配音

如果从 MuseScore 曲谱开始，先导出标准 MIDI，再用 `inspect` 查看实际导出的轨道、通道、音色编号和音域。在 `project.json` 里给每个需要单独录制的声部取一个名字，写入选择条件和自己的采样。路径相对于配置文件。

```json
{
  "midi": "song.mid",
  "tps": 96,
  "takes": [
    {
      "name": "lead",
      "match": {"track": 1},
      "samples": [
        {"slot": "harp", "file": "samples/lead-C4-short.wav", "root": 60, "gate_ms": 180},
        {"slot": "bass", "file": "samples/lead-C4-long.wav",  "root": 60, "gate_ms": 650},
        {"slot": "flute", "file": "samples/lead-C6.wav", "root": 84}
      ]
    },
    {
      "name": "low",
      "match": {"program": 32},
      "samples": [{"slot": "harp", "file": "samples/low-C2.wav", "root": 36}]
    }
  ]
}
```

已有资源包也可以直接取样。例如，下面的槽位会从 ZIP 里读取 `assets/mybank/sounds/keys/c4.ogg`，保持该段 Vorbis 音频的原始字节。查阅资源包 `sounds.json` 中的 `sounds` 条目即可找到采样标识；如果一个事件有多个随机变体，可以明确挑选其中一个。

```json
{"slot": "harp", "pack": "mybank.zip", "sound": "mybank:keys/c4", "root": 60}
```

- **声部划分**　`track` 和 `program` 从 0 开始，`channel` 是 1–16。多个条件需要同时满足。只用 `program` 可以合并多个 MIDI 轨道上的同一件乐器，用 `track` 可以让同音色的左右手各录一遍。若两个选择条件命中同一个音，工具会报告冲突。只想制作部分声部时，可在顶层设置 `"ignore_unmatched": true`。
- **采样与音高**　每个声部可使用 1–20 个不同的原版槽位。`root` 是原速采样的 MIDI 音高，对应音符盒第 12 档。可覆盖的音高为 `root − 12` 到 `root + 12`。例子里的 `harp` 和 `bass` 都演奏主奏乐器的 C4，分别承担短音和长音。另一个世界可以重新使用 `harp`。支持单声道 WAV、Ogg Vorbis 和 libsndfile 可以读取的其他单声道音频。[槽位与基底方块对照](src/redstone_music/bank.py)
- **时值**　`gate_ms` 是采样中希望视为持音的部分，省略时取整个文件时长。尾音可以长于持音。音符盒升高 12 个半音会以两倍速度播放，持音和尾音都会减半。工具先保证音高准确，再从覆盖这个音高的采样里挑持音误差最小的一条。音域缺口会具体报出，便于补采样。
- **节奏**　读取全局速度变化，按绝对时间取最近游戏刻。两条物理时钟分别负责偶数刻和奇数刻，后者使用活塞产生相位差。96 TPS 每游戏刻约 10.42 ms，单个起音的理论舍入误差最多约 5.21 ms。这个数字只描述布线计划，实际播放还取决于游戏运行速度。挤到同一刻的音会同时响。极密的和弦若没有可用支路，构建会报告对应声部。
- **力度**　用按键力度以及起音时的 MIDI CC7、CC11 选取距离，左右对称放置一对音符盒。CSV 中的响度是距离模型估计值。MIDI 的 CC64 延音踏板参与时值计算；一个音发出之后的连续表情变化可烘焙进采样。支持 PPQ 计时的标准 MIDI 类型 0、1，连续弯音需先离散化或做进采样。[Mido 的 MIDI 时间说明](https://mido.readthedocs.io/en/stable/files/midi.html)

## 在游戏里录制并合轨

**手动录制**适用于已有启动器和游戏录音软件。

1. 将 `performance/worlds/` 下要录的声部文件夹复制到游戏实例的 `saves/`，进入该世界。给每次录制用一份新副本，物理线路在一遍演奏结束后保持通电。
2. 在聊天里输入 `/tick rate 96`，数值和配置一致。游戏声音保留主音量以及“唱片机／音符盒”，关闭背景音乐与其他环境声，各声部使用相同音量设置。
3. 开始录游戏输出，按出生位置的按钮，等待乐曲结束和第二声同步音。将每次录制导出成 48 kHz 双声道 WAV，示例的文件名是 `takes/mallet.wav` 和 `takes/reed.wav`。保留同步音和中间的休止。
4. 运行 `redstone-music mix performance takes final-audio`。结果包括 `mix.flac`、`stems/` 下的 24 位分轨 FLAC，以及记录同步音相关度和时钟漂移的 `alignment.json`。各轨共用一个防削波增益。

**自动录制**通过已安装的原版客户端逐声部启动单人世界，自动设置 TPS、开始演奏、核对左右音符盒的发声次数并退出。每次使用单独的临时游戏目录。PCM 由游戏的 OpenAL Soft Wave 后端写入本地文件。[自动录制的启动参数和排错](docs/recording.md)

```powershell
redstone-music capture performance takes --launch vanilla.local.args --jdk "D:/Java/jdk-25"
redstone-music mix performance takes final-audio
```

## 复用已完成的录制计划

如果已经持有本项目早期生成的距离录制计划 ZIP，可以直接重建世界。归档根目录需要含有 `model.json`、`slots.tsv`、`triggers.tsv` 和 `packs/<声部>.zip`。该入口读取计划里现成的游戏刻、坐标、调音档和采样音量；为新录音附加两个同步音。源码仓库里的示例不依赖任何一首现成曲子的计划。

```powershell
redstone-music rebuild recording-plan.zip performance --template "D:/Minecraft/saves/Blank26"
```

## 项目结构

| 文件 | 职责 |
| --- | --- |
| [score.py](src/redstone_music/score.py)、[project.py](src/redstone_music/project.py) | MIDI、声部分配、量化、配器与误差输出 |
| [bank.py](src/redstone_music/bank.py)、[approved.py](src/redstone_music/approved.py) | 采样匹配、声音资源包、旧计划读取 |
| [circuit.py](src/redstone_music/circuit.py)、[world.py](src/redstone_music/world.py) | 实际使用过的物理布线、Anvil 区块、播放和录音机位 |
| [client.py](src/redstone_music/client.py)、[Recorder.java](src/redstone_music/Recorder.java)、[audio.py](src/redstone_music/audio.py) | 客户端启动、游戏发声核对、PCM 对齐和混音 |
| [music/](music/) 和 [mcpi/](mcpi/) | 早期版本的工程，原来的“音符优先／节奏优先”入口是 [music/test.py](music/test.py) |

运行回归测试可用 `python -m unittest discover -s tests`。游戏客户端、Java 运行时、商业音源、个人乐谱和整曲录制工程留在各自的本地目录。随仓库提供的试听使用 `demo` 命令生成的原创 MIDI 和合成采样。
