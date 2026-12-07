# RedstoneMusic · 从 MIDI 到红石音乐

把一首 MIDI 变成 **Minecraft Java 26.3** 里按下按钮就能演奏的世界。你可以走到任意一对音符盒旁边，看到它们的基底、调音档，以及把红石信号送过来的中继器。默认使用游戏自带的音色，也可以按自己的资源包设计配器。

## 从一首 MIDI 开始

准备 Python 3.9 或更高版本和一份 MIDI。在 Java 26.3 里新建一个普通单人世界，保存并退出。生成器只读取它的版本、规则和世界生成设置，另外写出一个新存档。下面假设模板位于 `saves/Template`，请换成自己启动器中的实际路径。

```sh
python -m pip install .
midi-noteblocks inspect song.mid
midi-noteblocks build song.mid result --template "saves/Template"
```

1. `inspect` 列出 MIDI 的轨号、通道、乐器编号、音高范围和建议使用的原版音色。默认配器按音域选用游戏现有的声音。例如，一段跨越多个八度的键盘声部可能在低音区使用贝斯音色。
2. 把 **`result/world` 整个文件夹**复制到当前游戏实例的 `saves` 目录，可以给这个文件夹改名。成功复制后，`level.dat` 应当直接位于该文件夹内。
3. 在单人游戏中打开名为 **MIDI · song** 的世界，按出生平台上的石按钮。区块就绪后，镜头会跟随正在演奏的线路。全曲结束后会回到按钮旁，可以再次播放。

默认速度是原版的 20 TPS。想让起音落得更准，可在生成命令末尾加 `--tps 96`，并在进入世界后执行一次 `/tick rate 96`。生成时的 TPS 和播放时的 TPS 应当相同，才能还原 MIDI 中的速度变化。目标游戏版本的数据包格式为 121.0，资源包格式为 97.1。[Java 26.3 更新说明](https://www.minecraft.net/en-us/article/minecraft-java-edition-26-3)

## 一个和弦怎样变成红石线路

假设钢琴的三个音和长笛的一个音同时开始。生成器会把它们放在同一个时间点对应的 X 坐标，各自设好基底和调音档。每个 MIDI 音符在中线两侧各有一个音符盒，两侧同刻发声。线路按下图的方式延续，音符盒正上方留空。

```text
                    音符盒（下方为音色基底）
                      │
前一级 → 中继器 → 实心方块 → 下一级中继器 → …    前进方向 +X
                      │
                    此处也可放同刻的另一个音符盒
```

中继器强充能前方的实心方块，紧邻它的音符盒在通电瞬间发声。每一级可延时 1～4 个红石刻。程序读取全曲速度变化，把起音取到最近的**游戏刻**。需要奇数游戏刻的起音时，两级黏性活塞启动一条相差一个游戏刻的并行线路。按钮和数据包负责启动、载入沿途区块和移动听者，逐音触发由实体电路完成。[布线代码](src/midi_noteblocks/circuit.py)

| 播放速度 | 一个红石刻 | 游戏刻间距 | 单个起音的最大取整误差 |
| --- | ---: | ---: | ---: |
| 20 TPS | 100 ms | 50 ms | 25 ms |
| 48 TPS | 41.67 ms | 20.83 ms | 10.42 ms |
| 96 TPS | 20.83 ms | 10.42 ms | 5.21 ms |

这些数值以游戏稳定运行在目标 TPS 为前提。落到同一游戏刻的两个起音会同时演奏。MIDI 力度、通道音量 CC7 和表情 CC11 决定起音时的放置距离，弱音放得更远。距离格点、玩家位置和采样自身响度都会影响听感。每个音符的原始时间、取整误差、音色、调音档和左右方块坐标都可以在 `result/notes.csv` 中查看。[Mojang 的音符盒说明](https://www.minecraft.net/en-us/article/block-week-note-block)

## 基底、调音档和资源包

普通音符盒下方的方块决定游戏调用的**声音事件**。本工具支持 20 个这样的槽位，包括铜块四种氧化程度对应的小号。每个槽位有 0～24 共 25 个调音档，相邻两档相差一个半音。原版无资源包时，常见的三个例子如下。[Mojang 对铜块音色的说明](https://www.minecraft.net/en-us/updates/tiny-takeover-drop)

| 基底 | 槽位 | 原版音域（0～24 档） | 12 档的 MIDI 音高 |
| --- | --- | --- | ---: |
| 泥土 | `harp`，竖琴／钢琴 | F♯3～F♯5 | 66 |
| 橡木木板 | `bass`，贝斯 | F♯1～F♯3 | 42 |
| 黏土块 | `flute`，长笛 | F♯4～F♯6 | 78 |

资源包可以把这些声音事件分别指向自己的 OGG 采样。举例来说，在 `assets/minecraft/sounds.json` 中写下这段配置，**放在木板上的音符盒**就会使用 `assets/mybank/sounds/keys/c3.ogg`。推荐使用单声道 Ogg Vorbis，以保留游戏的位置音效和距离衰减。

```json
{
  "block.note_block.bass": {
    "replace": true,
    "sounds": ["mybank:keys/c3"]
  }
}
```

将 `pack.mcmeta` 和 `assets` 放在资源包 ZIP 的最外层。用于 26.3 的 `pack.mcmeta` 可以写成 `{"pack":{"description":"My note blocks","min_format":[97,1],"max_format":[97,1]}}`。上面的 `mybank` 是自定义命名空间，须与采样文件夹名一致。

如果该采样本身是 C3，在配器中填入 `"root": 48`。12 档会以原速播放 C3，0 档是 C2，24 档是 C4。对有音高的乐器，生成器使用 **调音档 = 12 + MIDI 音高 − root**。如果一个槽位覆盖不了整段旋律，可以把另一个基底换成同一种乐器的高音区采样。遇到所有槽位都覆盖不到的音，生成器会报出声部、时间与 MIDI 音高，以便你调整配器。

**中继器决定何时起音，采样决定响多久。** 持续给音符盒通电只会触发一次。升高一个八度会让同一段采样以两倍速播放，时长减半。例如在 12 档有效时长为 400 ms 的采样，24 档约为 200 ms。想兼顾音高和时值，可以让两个槽位分别装同一乐器的短音和长音，填写它们在 12 档的 `gate_ms`。生成器会先筛选能准确还原音高的槽位，再按变调后的时长选最接近 MIDI 时值的一项。未提供时长时优先选择变调幅度较小的槽位。

## 为自己的 MIDI 分配音色

```sh
midi-noteblocks init song.mid mapping.json
midi-noteblocks build song.mid ensemble --template "saves/Template" --mapping mapping.json
```

`init` 会根据这首 MIDI 写出可编辑的原版配器。若准备自己制作资源包，可用 `midi-noteblocks init song.mid custom.json --custom`。它按各声部实际用到的音高分配覆盖音域所需的槽位，写出每个采样应录制的基准音高。拿这份配器制作资源包，或按已有采样改写其中的 `root` 和 `gate_ms`。下面是一段双声部配置的完整例子，假设两件乐器分别位于 MIDI 通道 1 和 2。

```json
{
  "parts": [
    {
      "id": "keys",
      "match": {"channel": 1},
      "slots": [
        {"instrument": "bass", "root": 48, "gate_ms": 400},
        {"instrument": "harp", "root": 72, "gate_ms": 400},
        {"instrument": "pling", "root": 72, "gate_ms": 900}
      ]
    },
    {
      "id": "wind",
      "match": {"channel": 2},
      "slots": [{"instrument": "flute", "root": 78}]
    }
  ]
}
```

这里的 `root` 和 `gate_ms` 描述**资源包里已有采样**的音高和时长。改这两个数字会改变生成器匹配音符的方式，游戏中听到的声音来自实际启用的资源包。可以在游戏里手动启用它，也可以在生成时传入自己的 ZIP。

```sh
midi-noteblocks build song.mid ensemble-custom --template "saves/Template" --mapping custom.json --pack my-sounds.zip
```

**多个音色一起演奏**时，默认把所有匹配的声部生成在同一个世界，使用同一条时间线和同一个资源包。每个基底槽位在该世界里对应一种采样配置，需要给不同声音分配不同槽位。原版配器可以让几个声部共用相同的原版音色。同音色的多个 MIDI 轨也可以用同一条 `match` 规则归入一个声部。

**只生成一个音色**时，加 `--part` 和配器里的声部 ID。例如下方命令使用前面双声部例子中的 `keys`。独立世界可以各用自己的包，重复利用同一组基底。每个声部都保留相对 MIDI 零点的休止和起音，需要时可分别录下，再手工对齐合并音频。

```sh
midi-noteblocks build song.mid keys-only --template "saves/Template" --mapping mapping.json --part keys --pack my-keys.zip
```

## MIDI 输入约定

- 支持以 PPQ 计时的标准 MIDI Type 0 和 Type 1。各轨共享全曲速度表，支持中途变速、乐器切换和延音踏板 CC64。持续音内部的力度变化以采样自身的包络为准。
- `match` 可按 `track`、`channel`、`program` 和 `pitches` 筛选。轨号及乐器编号从 0 开始，通道从 1 开始。全曲模式要求每个可听音符恰好匹配一个声部。正在发声时发生的 MIDI 弯音，需要先离散化为可放置的音高。
- GM 第 10 通道的音符编号表示鼓件。默认草案把底鼓、军鼓和其他打击声分给三个原版打击槽位。可按鼓件编辑 `"pitches": [35, 36]`，用 `"tune": 12` 指定固定调音档。全部基底及其游戏 ID 见[槽位表](src/midi_noteblocks/instruments.py)。

安装后，在源码根目录运行 `python -m unittest discover -s tests`，可以检查 MIDI 变速、踏板、音高与时长匹配、同刻和弦和存档生成。
