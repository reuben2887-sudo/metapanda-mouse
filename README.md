# 玄熊猫鼠标（Metapanda Mouse）

一款面向 Linux Mint / Ubuntu 的玄熊猫鼠标社区工具，不是玄派官方驱动。通过鼠标的 HID 接口直接通信，不依赖系统指针速度设置。

## 项目声明

- 本项目由 Kimi 全程编写代码；维护者负责实机测试、Bug 反馈，并参与 UI 调整。
- 本项目仅适用于 Linux，目前仅在 Linux Mint 上完成实机测试。
- 目前仅在维护者个人使用的玄派玄熊猫鼠标 P1 Pro Max 4K 版（PAW3395）上测试无问题；其他型号、固件和系统环境请自行验证。

## 功能

- 显示鼠标电量、电压换算电量和充电状态。
- 读取、切换和编辑鼠标内部 DPI 档位。
- 支持 50–26000 DPI，步进 50。
- 一键写入官方默认七档：800、1600、2400、3200、6400、13000、26000 DPI。
- 调整鼠标硬件回报率：125、250、500、1000、2000、4000 Hz。
- 追加 LOD（静默高度）功能：支持 1 mm 和 2 mm，2 mm 为推荐选项。
- Wayland 修复：改善 HID 权限兼容和任务栏图标关联。
- 支持有线端点和 2.4G 接收器端点。

当前适配的设备 ID：

- `3554:f5ab`：有线端点。
- `3554:f5ac`：4K 接收器。
- `3554:f5a9`：旧 1K 接收器端点。

其他型号或固件不应仅凭相同品牌推断兼容。

## 安装

在 Releases 页面下载最新的 `metapanda-mouse_*_all.deb`，然后在安装包所在目录运行：

```bash
sudo apt install ./metapanda-mouse_1.1.1_all.deb
```

安装后在应用菜单搜索“玄熊猫鼠标”，或运行：

```bash
metapanda-mouse
```

依赖为 Python 3、PyGObject、GTK 3 和 udev，使用 `apt` 安装时会自动处理。

## 使用

- DPI 区域点击已有档位即可直接切换。
- 输入数值后点击“写入当前档”，会改写当前选中的 DPI 档位。
- 点击“官方七档”可恢复默认七档。
- 回报率区域用于直接写入鼠标硬件回报率。
- LOD 区域可切换 1 mm 或 2 mm（推荐）静默高度。
- 写入操作均需要鼠标回复并回读确认。

首次修改 DPI 前，程序会保存原始配置到：

```text
~/.local/share/metapanda-mouse/dpi-backup.json
```

## 从源码构建 DEB

```bash
git clone https://github.com/reuben2887-sudo/metapanda-mouse.git
cd metapanda-mouse
bash build-deb.sh
sudo apt install ./dist/metapanda-mouse_1.1.1_all.deb
```

构建需要 `dpkg-deb`；桌面文件校验使用 `desktop-file-utils`。

## 卸载

```bash
sudo apt remove metapanda-mouse
```

卸载不会删除用户目录中的 DPI 备份。

## 协议与许可

HID 协议实现参考了 [FerrisPulse](https://github.com/Afang555/FerrisPulse)，默认 DPI 参数及高 DPI 编码通过玄派官方 V1.0.0.4 配置和程序核实。本项目并非玄派官方软件。

源码采用 [GNU GPL v3 或更高版本](LICENSE)。
