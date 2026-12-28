# AX7020 Linux 关键点识别与统一控制面板

这是新版源码，保留根目录旧 TinyCNN 工程用于对照。OV5640 → PL 图像通路 → PS ARM Linux 掌检/手部关键点 → V/OPEN/FIST 规则与时间确认 → UART CMD1 → WeAct → Wi-Fi/MAVLink → 飞控。识别独立运行在板上，电脑负责预览和操作；没有 PL 神经网络加速。

## 本次版本

- 预训练模型，无需重新训练；ncnn 关键点推理、手部跟踪、降低掌检频率、V 全画面恢复。
- 面板支持识别预览、STATUS、ENABLE、Windows 相机、油门与缓降时长编译烧录、飞控 ps/IMU 参数读写。
- WeAct 配置：上升27%、保持18%、下降15%，变化15个百分点/秒，握拳缓降3秒。仅为当前样机参数，不提供自动定高。
- V上升，张掌居中保持/移动控制平移，握拳LAND。无手的STOP帧是回中/保持；面板红色STOP才是急停锁机。

## 获取与使用

本目录是**源码发布，不是解压即用的离线运行包**。不包含 Xilinx/Arduino 工具安装包、驱动、静态链接可执行文件、Linux启动镜像、摄像头硬件bit及模型权重。原本地完整包未公开上传。

1. Windows 安装 Python（含Tk），执行 `python -m pip install -r control_panel/requirements.txt`。
2. 复制 `control_panel/settings.example.json` 为 `settings.json`，按本机安装位置填写工具路径及串口；`external/`只是配置示例，不含工具。
3. 在 `firmware/GestureFlightBridge/flight_config.h` 填写自己的无人机 Wi-Fi 信息。公开版本已替换成占位符。
4. 从官方渠道安装 Xilinx SDK 2019.1 的 XSDB/hw_server、Arduino CLI、ESP32板包2.0.7及相应USB驱动；它们仍受各自许可约束。
5. 准备匹配硬件的启动资产和ARM程序后，运行 `control_panel/start.bat`。仅启动面板不会连接设备或解锁。新机器必须先拆桨核验。

### 必需的运行资产

相对本目录：`boot/image.ub`、`boot/uboot.bin`、`boot/system.dtb`；`hardware/design_1_wrapper.bit`、`hardware/ps7_init.tcl`；`deploy/camera_bootstrap.elf`、`deploy/ncnn/tracking_bench`；`build_support/ramcopy`；`models/palm_detection_mediapipe_2023feb.onnx`；`deploy/ncnn/handpose_estimation_mediapipe_2023feb.ncnn.param`和`.bin`。这些不能由安装Python自动生成；构建/提供匹配资产后才能初始化板子。

编译源码参考：C++11、ARMv7 Linux工具链、OpenCV（core/dnn/imgproc）、ncnn。根目录CMake仅为初始推理基准；完整实时程序入口是 `tracking_benchmark.cpp`，不能把基准程序误当成完整实时程序。内存/VDMA布局属于本项目硬件设计，换bitstream需重新核对。

## 预训练模型与第三方代码

模型与包装参考固定于 OpenCV Zoo 提交 `48b10fa505aeb51fbd127fc60a5c660040e823b7`：

- [手掌检测](https://github.com/opencv/opencv_zoo/tree/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/palm_detection_mediapipe)
- [手部关键点](https://github.com/opencv/opencv_zoo/tree/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/handpose_estimation_mediapipe)
- [ncnn](https://github.com/Tencent/ncnn)

保留 `vendor/` 中 Apache-2.0 与 ncnn 许可。模型权重与静态二进制本次不再分发，需按上游许可获取、转换与构建。仓库原有授权边界见根目录THIRD_PARTY_NOTICES.md；不能将文档MIT许可覆盖到第三方组件或既有固件。

## 验证范围

当前源码来自已完成真板摄像头和飞控联机的本机版本。公开整理版只核验源码一致性、配置脱敏及面板16项模拟回归；尚未完成另一台电脑从零搭建与实板验证。不会把串口重发20Hz称为视觉20FPS。
