# 自托管中文答辩语音

这个服务在 CPU 上离线朗读答辩问题，并用 Vosk 将学生的普通话回答转为文字。管理员可以独立绑定朗读与转写模型。模型下载完成后，语音服务可断网运行，无需厂商 API Key，也没有按字数、时长或调用次数收取的语音接口费。主机、存储和下载流量由部署方承担。负责检索和评分的向量、会话模型沿用各自的供应商与计费方式。

## 已有服务从哪里检查

已安装的站点先[核对模型清单并试读、试转写](#检查模型)，然后查[能力绑定](#绑定数据库供应商)和[学生端练习](#从学生端验收)。配置在「系统设置 → AI 服务」维护。排查时沿用原模型目录与端口，无需重新安装或导入演示数据。

[语音服务](server.py)向业务后端提供以下接口。学生浏览器通过已登录的业务会话访问本轮题目，不能直接连接服务器的回环地址。

| 操作 | 语音服务 | 业务端核对点 |
| --- | --- | --- |
| 检查配置 | `GET /v1/models` | `GET /api/v1/ai/defense/speech-capabilities` 返回语音能力及录音时限。清单只检查指定文件是否存在 |
| 朗读 | `POST /v1/audio/speech` | 回传 WAV。设备本地朗读成功时可跳过服务器合成 |
| 转写 | `POST /v1/audio/transcriptions` | 发送录音，核对返回的 `text` 和实际口述。摄像头画面留在浏览器 |

## 安装并启动

下面以 Linux x86_64、Python 3.12 和直接运行在同一台主机上的业务后端为例。从项目根目录执行，语音依赖和模型安装在当前用户的数据目录中。

```bash
cd services/practice_voice
voice_dir="${XDG_DATA_HOME:-$HOME/.local/share}/thesis-practice-voice"
mkdir -p "$voice_dir"
python3.12 -m venv "$voice_dir/venv"
"$voice_dir/venv/bin/python" -m pip install -r requirements.txt
"$voice_dir/venv/bin/python" fetch_models.py "$voice_dir/models"
"$voice_dir/venv/bin/python" server.py --models "$voice_dir/models" --port 18285
```

安装器下载 Piper「超文」、中英双语 MeloTTS 和普通话 Vosk。安装器会校验固定版本的权重和词表来源。首次安装需要访问模型及词表发布站点。重启服务时复用同一模型目录。长期运行时，可将最后一条命令交给主机的进程管理器，使用虚拟环境、模型目录和 `server.py` 的绝对路径。

服务仅监听 `127.0.0.1`，默认端口为 `18285`。业务后端须能从自身所在的网络访问此地址。若运行环境不同，先从业务后端核对实际可达地址和端口。服务自身没有账号校验，避免直接开放给公网。

## 检查模型

从业务后端所在环境检查模型清单。模型文件齐全时会列出以下三项。

| 能力 | 模型 ID | 使用场景 |
| --- | --- | --- |
| 朗读 | `piper-chaowen-zh` | 纯中文问题用 22.05 kHz 普通话音色。含拉丁字母的问题整题交给双语 MeloTTS，以保留技术名词，合成时间也会变长。 |
| 朗读 | `melo-tts-zh` | 固定使用原有中英双语音色。 |
| 转写 | `vosk-small-cn` | 接收 16 kHz 单声道录音。 |

```bash
curl --fail --silent --show-error http://127.0.0.1:18285/v1/models
```

可先用一条短问题实测合成。下列命令将结果保存到临时目录，并打印采样率和时长。

```bash
voice_check_dir="$(mktemp -d)"
curl --fail --silent --show-error http://127.0.0.1:18285/v1/audio/speech \
  -H 'Content-Type: application/json' \
  -d '{"model":"piper-chaowen-zh","input":"请说明你的系统如何处理重复提交。","voice":"default","response_format":"wav"}' \
  -o "$voice_check_dir/question.wav"
python3.12 - "$voice_check_dir/question.wav" <<'PY'
import sys
import wave

with wave.open(sys.argv[1]) as audio:
    print(f"{audio.getframerate()} Hz, {audio.getnframes() / audio.getframerate():.2f} 秒")
PY
```

如已安装 FFmpeg，可将同一段语音转换为录音接口使用的单声道 16 kHz PCM16，再检查 Vosk 是否返回含中文字的 `text`。这一步可以在没有麦克风的服务器上完成。

```bash
ffmpeg -loglevel error -i "$voice_check_dir/question.wav" -ac 1 -ar 16000 -c:a pcm_s16le "$voice_check_dir/answer.wav"
curl --fail --silent --show-error http://127.0.0.1:18285/v1/audio/transcriptions \
  -F 'model=vosk-small-cn' -F "file=@$voice_check_dir/answer.wav;type=audio/wav"
```

## 绑定数据库供应商

1. 管理员打开「系统设置 → AI 服务 → 添加供应商」，选择「自定义(OpenAI 兼容)」。名称可填「本机中文答辩语音」，Base URL 填 `http://127.0.0.1:18285/v1`，API Key 留空，启用并保存。
2. 在该供应商所在行点「刷新模型」。在「能力绑定」中为「答辩语音」选择该供应商和 `piper-chaowen-zh`，为「回答转写」选择同一供应商和 `vosk-small-cn`，点「保存绑定」。
3. 为出题与评分配置「会话模型」，为学生材料索引配置「向量模型」。语音模型仅负责把已有问题读出、把口头回答转成文字。供应商、模型和能力绑定由后端从数据库读取。

## 从学生端验收

1. 以已通过选题的学生身份，通过 HTTPS 或本机地址访问「AI 知识准备」。上传本人报告、源码 ZIP 或同步符合条件的本期材料。保持页面可见，待至少一份材料[就绪](../../docs/project-design.md#学生练习材料何时就绪)后再发起练习。
2. 在「模拟答辩」点击「开始视频答辩」，允许浏览器使用摄像头和麦克风。应能看见本机预览、计时和收音状态，听见完整的中文提问。默认不显示题目文字。需要字幕时，在开始前打开「题目字幕」。回答始终通过口述提交。
3. 题目播完后直接口述。连续回答后通常停顿约 2.2 秒即可交接，犹豫或有较长句中停顿时会等待至 3 秒。系统保留句中停顿和末尾半秒静音，将录音发给配置的识别模型，再按本人的材料和转写结果播报下一题。单次回答最多 90 秒，上传上限较低时自动缩短。检测到说话后，也可点「结束回答并转写」提前结束。暂停会释放摄像头和麦克风，恢复后需重新录制尚未提交的回答。无语音或无法识别时检查能否重新作答。若网络中断，同一轮重试可复用暂存在页面内存中的录音。
4. 有增强普通话音色时可以直接在设备上朗读。其余设备先请求已绑定的神经语音。有普通本机音色时，等待约 4 秒可改用该音色。没有普通话音色时，等待约 16 秒后才准备站内应急朗读。若服务直接返回错误，可立即回退。切换后会取消这次服务器请求。
5. 结束后主动打开练习报告，检查每道题的材料引用、转写文字和要点核对。摄像头画面由浏览器本地处理。语音服务与向量、会话服务各自绑定，后两者可使用独立的云端供应商。

### 故障定位

| 现象 | 检查步骤 |
| --- | --- |
| 有模型 ID 但读不出题 | 用同一模型合成短句，分别试纯中文和含英文缩写的题目。超文处理含拉丁字母的问题会用到双语模型 |
| 能听到题目，回答后没有下一题 | 浏览器能在本地朗读。请另查麦克风权限、有效音量、转写绑定和返回文字，确认本轮已提交。切页或设备断开后，从练习记录恢复 |
| 练习结束后报告仍在等待 | 进入[后台工作进程](../../docs/verification.md#后台工作进程)核对 `reports` 消费者与 Beat。报告失败后点「重试生成报告」。练习总分只统计主问题，追问单列反馈 |

前端构建后可用[浏览器回归脚本](../../frontend/scripts/verify-live-defense-browser.mjs)模拟设备、朗读失败和报告重试。在 `frontend/` 指定 `CHROMIUM_BINARY` 后执行 `node scripts/verify-live-defense-browser.mjs`。可另加 `OFFLINE_TTS=1` 检查站内朗读，或 `OFFLINE_TTS=rate-limit` 检查 HTTP 429 后的切换。验收真实语音仍需用实际设备完成朗读和口述。

## 开源来源

- 中文音色使用 Piper「超文」重新训练的版本，中文录音以 CC0 发布。其英语底座来自 Hi-Fi TTS（NVIDIA Corporation）的 Cori Samuel（reader 92）录音，数据许可为 CC BY 4.0。安装时为原权重添加 sherpa-onnx 元数据，附带两份模型卡及拼音词典许可。[超文模型卡](https://huggingface.co/rhasspy/piper-voices/blob/b9110752e0ab85cfcf6fc4606b9a08df4c5c1c25/zh/zh_CN/chaowen/medium/MODEL_CARD) · [底座署名](https://huggingface.co/rhasspy/piper-voices/blob/b9110752e0ab85cfcf6fc4606b9a08df4c5c1c25/en/en_US/hifi_tts_92/medium/MODEL_CARD) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)
- 中英双语朗读使用 MyShell.ai 的 MeloTTS 模型及 sherpa-onnx CPU 推理引擎。选用的中英双语 ONNX 模型附带 MIT 许可证，模型和许可证均由下载脚本按版本校验。[MeloTTS](https://github.com/myshell-ai/MeloTTS) · [ONNX 模型](https://huggingface.co/csukuangfj/vits-melo-tts-zh_en) · [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx)
- 服务器转写使用 Vosk 的 `vosk-model-small-cn-0.22`。官方将该普通话小模型列为 Apache 2.0 许可。[Vosk](https://github.com/alphacep/vosk-api) · [官方模型清单](https://alphacephei.com/vosk/models)
- 浏览器的离线普通话合成使用本站随前端分发的 Spellophone / eSpeak NG，遵循 GPL-3.0-or-later。前端随包提供许可证、对应版本的源码和构建说明入口。[组件许可与源码指引](../../frontend/public/practice-voice/NOTICE.txt)
