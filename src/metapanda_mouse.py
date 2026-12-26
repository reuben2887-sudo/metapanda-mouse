#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Protocol reference: https://github.com/Afang555/FerrisPulse

import fcntl
import glob
import json
import os
import select
import struct
import sys
import threading
import time

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

VID = 0x3554
PIDS = {0xF5A9, 0xF5AB, 0xF5AC}
HIDIOCGRDESCSIZE = 0x80044801
HIDIOCGRDESC = 0x90044802
HIDIOCSOUTPUT17 = 0xC011480B
VENDOR_REPORT = bytes.fromhex(
    "06 02 ff 09 02 a1 01 85 08 15 00 26 ff 00 75 08 "
    "95 10 09 02 81 00 09 02 91 00"
)
POLLING_CODES = {125: 8, 250: 4, 500: 2, 1000: 1, 2000: 16, 4000: 32}
POLLING_VALUES = {code: hz for hz, code in POLLING_CODES.items()}
DEFAULT_DPI = (800, 1600, 2400, 3200, 6400, 13000, 26000)
BACKUP_PATH = os.path.expanduser("~/.local/share/metapanda-mouse/dpi-backup.json")
VOLTAGE_POINTS = (
    3050, 3420, 3480, 3540, 3600, 3660, 3720, 3760, 3800, 3840, 3880,
    3920, 3940, 3960, 3980, 4000, 4020, 4040, 4060, 4080, 4110,
)


class MouseError(Exception):
    pass


def command(number):
    report = bytearray(17)
    report[0] = 8
    report[1] = number
    report[16] = (0x55 - sum(report[:16])) & 0xFF
    return bytes(report)


def valid_report(report):
    return len(report) == 17 and report[0] == 8 and sum(report) & 0xFF == 0x55


def matching_response(request, response):
    if not valid_report(response) or request[1] != response[1]:
        return False
    if request[1] == 7:
        return request[2:16] == response[2:16]
    if request[1] == 8:
        return request[2:6] == response[2:6]
    return True


def read_descriptor(fd):
    size_buffer = bytearray(4)
    fcntl.ioctl(fd, HIDIOCGRDESCSIZE, size_buffer, True)
    size = struct.unpack("I", size_buffer)[0]
    if size > 4096:
        raise MouseError("无效的 HID 描述符")
    buffer = bytearray(struct.pack("I", size) + bytes(4096))
    fcntl.ioctl(fd, HIDIOCGRDESC, buffer, True)
    return bytes(buffer[4:4 + size])


def find_devices():
    devices = []
    access_error = None
    for uevent_path in sorted(glob.glob("/sys/class/hidraw/hidraw*/device/uevent")):
        values = {}
        try:
            with open(uevent_path, encoding="utf-8") as uevent:
                for line in uevent:
                    key, separator, value = line.rstrip().partition("=")
                    if separator:
                        values[key] = value
            parts = values.get("HID_ID", "").split(":")
            if len(parts) != 3:
                continue
            vendor = int(parts[1], 16)
            product = int(parts[2], 16)
            if vendor != VID or product not in PIDS:
                continue
            name = values.get("HID_NAME", "玄熊猫鼠标")
            path = "/dev/" + uevent_path.split("/")[4]
            fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
            try:
                if VENDOR_REPORT in read_descriptor(fd):
                    devices.append((path, product, name))
            finally:
                os.close(fd)
        except PermissionError as error:
            access_error = error
        except (OSError, ValueError):
            continue
    if not devices:
        if access_error is not None:
            raise MouseError("没有鼠标 HID 接口的访问权限")
        raise MouseError("未找到鼠标，请连接鼠标有线或 2.4G 接收器")
    priority = {0xF5AC: 0, 0xF5AB: 1, 0xF5A9: 2}
    devices.sort(key=lambda device: priority[device[1]])
    return devices


def find_device(product=None):
    devices = find_devices()
    if product is None:
        return devices[0]
    for device in devices:
        if device[1] == product:
            return device
    raise MouseError("原来的鼠标连接端点已断开，请刷新后重试")


def exchange(fd, request):
    while True:
        try:
            os.read(fd, 4096)
        except BlockingIOError:
            break
    fcntl.ioctl(fd, HIDIOCSOUTPUT17, request)
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        readable, _, _ = select.select([fd], [], [], deadline - time.monotonic())
        if not readable:
            break
        response = os.read(fd, 17)
        if matching_response(request, response):
            return response
    raise MouseError("鼠标没有响应，可能已休眠或断开")


def estimate_percent(millivolts):
    if millivolts <= VOLTAGE_POINTS[0]:
        return 0
    if millivolts >= VOLTAGE_POINTS[-1]:
        return 100
    for upper in range(1, len(VOLTAGE_POINTS)):
        if millivolts <= VOLTAGE_POINTS[upper]:
            low = VOLTAGE_POINTS[upper - 1]
            high = VOLTAGE_POINTS[upper]
            return int((upper - 1) * 5 + (millivolts - low) * 5.0 / (high - low))
    return 100


def valid_block(memory, offset, count):
    return sum(memory[offset:offset + count]) & 0xFF == 0x55


def read_memory(fd):
    memory = bytearray(44)
    required = 12
    address = 0
    while address < required:
        count = min(10, required - address)
        request = bytearray(command(8))
        request[3] = address >> 8
        request[4] = address & 0xFF
        request[5] = count
        request[16] = (0x55 - sum(request[:16])) & 0xFF
        response = exchange(fd, bytes(request))
        memory[address:address + count] = response[6:6 + count]
        if address == 0 and 1 <= memory[2] <= 8:
            required = max(12, 12 + memory[2] * 4)
        address += count
    return memory


def decode_dpi(value, extension):
    high = (extension >> 2) & 3
    if extension & 0x33 or (extension >> 6) & 3 != high:
        raise MouseError("鼠标 DPI 扩展编码尚未支持，未做任何修改")
    return (value + (high << 8) + 1) * 50


def encode_dpi(dpi):
    if not 50 <= dpi <= 26000 or dpi % 50:
        raise MouseError("DPI 必须是 50 到 26000 之间、50 的整数倍")
    encoded = dpi // 50 - 1
    low = encoded & 0xFF
    high = encoded >> 8
    extension = (high << 2) | (high << 6)
    checksum = (0x55 - low - low - extension) & 0xFF
    return bytes((low, low, extension, checksum))


def read_state(fd, product, name):
    online = exchange(fd, command(3))
    if online[5] != 1 or online[6] != 1:
        raise MouseError("鼠标当前离线或休眠")

    battery = exchange(fd, command(4))
    percent = None
    charging = False
    millivolts = None
    if battery[5] == 2 and battery[6] <= 100 and battery[7] <= 1:
        millivolts = battery[8] * 256 + battery[9]
        charging = battery[7] == 1
        if millivolts == 0 or charging:
            percent = battery[6]
        elif 2500 <= millivolts <= 4500:
            percent = estimate_percent(millivolts)

    memory = read_memory(fd)

    if not all((valid_block(memory, 0, 2), valid_block(memory, 2, 2),
                valid_block(memory, 4, 2), valid_block(memory, 10, 2))):
        raise MouseError("鼠标返回了无效的配置数据")
    count = memory[2]
    current = memory[4]
    if not 1 <= count <= 8 or current >= count:
        raise MouseError("鼠标返回了未知的 DPI 档位")
    stages = []
    for index in range(count):
        offset = 12 + index * 4
        if not valid_block(memory, offset, 4):
            raise MouseError("鼠标返回了无效的 DPI 校验数据")
        x_dpi = decode_dpi(memory[offset], memory[offset + 2])
        y_dpi = decode_dpi(memory[offset + 1], memory[offset + 2])
        if x_dpi > 26000 or y_dpi > 26000:
            raise MouseError("鼠标返回了超出范围的 DPI")
        stages.append((x_dpi, y_dpi))

    return {
        "name": name,
        "product": product,
        "transport": "有线" if product == 0xF5AB else "2.4G",
        "percent": percent,
        "charging": charging,
        "millivolts": millivolts,
        "stages": stages,
        "stage": current,
        "memory": bytes(memory).hex(),
        "lod": memory[10] if memory[10] in (1, 2) else None,
        "polling_rate": POLLING_VALUES.get(memory[0], 0),
        "polling_rates": [125, 1000] if product == 0xF5A9 else list(POLLING_CODES),
    }


def query():
    errors = []
    for path, product, name in find_devices():
        try:
            fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
            try:
                return read_state(fd, product, name)
            finally:
                os.close(fd)
        except (MouseError, OSError) as error:
            errors.append(str(error))
    raise MouseError(errors[-1] if errors else "鼠标读取失败")


def write_block(fd, address, data):
    if not 1 <= len(data) <= 10:
        raise MouseError("无效的鼠标写入长度")
    request = bytearray(command(7))
    request[3] = address >> 8
    request[4] = address & 0xFF
    request[5] = len(data)
    request[6:6 + len(data)] = data
    request[16] = (0x55 - sum(request[:16])) & 0xFF
    exchange(fd, bytes(request))


def write_setting(fd, address, value):
    write_block(fd, address, bytes((value, (0x55 - value) & 0xFF)))


def set_stage(target, product=None):
    path, product, name = find_device(product)
    fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
    try:
        before = read_state(fd, product, name)
        if not 0 <= target < len(before["stages"]):
            raise MouseError("目标 DPI 档位不存在")
        if before["stage"] == target:
            return before
        write_setting(fd, 4, target)
        after = read_state(fd, product, name)
        if after["stage"] != target:
            raise MouseError("DPI 回读不一致，未确认切换成功")
        return after
    finally:
        os.close(fd)


def set_polling_rate(target, product=None):
    if target not in POLLING_CODES:
        raise MouseError("不支持的回报率")
    path, product, name = find_device(product)
    fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
    try:
        before = read_state(fd, product, name)
        if target not in before["polling_rates"]:
            raise MouseError("当前连接端点不支持此回报率")
        if before["polling_rate"] == target:
            return before
        write_setting(fd, 0, POLLING_CODES[target])
        after = read_state(fd, product, name)
        if after["polling_rate"] != target:
            raise MouseError("回报率回读不一致，未确认切换成功")
        return after
    finally:
        os.close(fd)


def set_lod(target, product=None):
    if target not in (1, 2):
        raise MouseError("LOD 仅支持 1 mm 和 2 mm")
    path, product, name = find_device(product)
    fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
    try:
        before = read_state(fd, product, name)
        if before["lod"] == target:
            return before
        try:
            write_setting(fd, 10, target)
        except MouseError:
            pass
        after = read_state(fd, product, name)
        if after["lod"] != target:
            raise MouseError("LOD 回读不一致，未确认切换成功")
        if after["polling_rate"] != before["polling_rate"] or after["stages"] != before["stages"]:
            raise MouseError("检测到其他鼠标参数异常变化")
        return after
    finally:
        os.close(fd)


def save_dpi_backup(state):
    if os.path.exists(BACKUP_PATH):
        return
    os.makedirs(os.path.dirname(BACKUP_PATH), exist_ok=True)
    data = {
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "product": state["product"],
        "dpi_stages": state["stages"],
        "current_stage": state["stage"],
        "polling_rate": state["polling_rate"],
        "memory": state["memory"],
    }
    temporary = BACKUP_PATH + ".tmp"
    with open(temporary, "w", encoding="utf-8") as backup:
        json.dump(data, backup, ensure_ascii=False, indent=2)
    os.replace(temporary, BACKUP_PATH)


def restore_dpi_memory(fd, state):
    memory = bytes.fromhex(state["memory"])
    count = memory[2]
    for index in range(count):
        offset = 12 + index * 4
        write_block(fd, offset, memory[offset:offset + 4])
    write_setting(fd, 2, count)
    write_setting(fd, 4, state["stage"])


def set_dpi_stages(values, product=None):
    values = tuple(values)
    if not 1 <= len(values) <= 7:
        raise MouseError("DPI 档位数必须是 1 到 7")
    blocks = [encode_dpi(value) for value in values]
    path, product, name = find_device(product)
    fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
    try:
        before = read_state(fd, product, name)
        current_values = tuple(x for x, _ in before["stages"])
        if values == current_values:
            return before
        save_dpi_backup(before)
        original = bytes.fromhex(before["memory"])
        try:
            if before["stage"] >= len(values):
                write_setting(fd, 4, 0)
            if len(values) <= len(before["stages"]):
                if len(values) != len(before["stages"]):
                    write_setting(fd, 2, len(values))
                for index, block in enumerate(blocks):
                    offset = 12 + index * 4
                    if original[offset:offset + 4] != block:
                        write_block(fd, offset, block)
            else:
                for index, block in enumerate(blocks):
                    offset = 12 + index * 4
                    if original[offset:offset + 4] != block:
                        write_block(fd, offset, block)
                write_setting(fd, 2, len(values))
            after = read_state(fd, product, name)
            actual = tuple(x for x, _ in after["stages"])
            if actual != values:
                raise MouseError("DPI 档位表回读不一致")
            if after["polling_rate"] != before["polling_rate"]:
                raise MouseError("检测到回报率异常变化")
            return after
        except Exception as error:
            try:
                restore_dpi_memory(fd, before)
                read_state(fd, product, name)
            except Exception as rollback_error:
                raise MouseError(
                    "DPI 写入及自动恢复均失败，备份位于 " + BACKUP_PATH
                    + "：" + str(rollback_error)
                )
            raise MouseError("DPI 写入失败，已恢复原配置：" + str(error))
    finally:
        os.close(fd)


class MouseWindow(Gtk.Window):
    def __init__(self, application):
        super().__init__(application=application, title="玄熊猫鼠标")
        self.set_default_size(560, 500)
        self.set_resizable(False)
        self.set_border_width(20)
        self.set_icon_name("input-mouse")
        self.backend_busy = False
        self.destroyed = False
        self.updating = False
        self.state = None
        self.dpi_buttons = []
        self.polling_buttons = []
        self.lod_buttons = []

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.add(box)

        self.battery_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.battery_box.set_halign(Gtk.Align.CENTER)
        self.battery_box.set_valign(Gtk.Align.CENTER)

        self.battery_title = Gtk.Label()
        self.battery_title.set_text("电量")
        self.battery_title.set_margin_top(6)
        self.battery_title.set_size_request(52, -1)
        self.battery_title.set_xalign(1.0)
        self.battery_title.set_yalign(0.5)
        self.battery_title.set_valign(Gtk.Align.CENTER)
        self.battery_box.pack_start(self.battery_title, False, False, 0)

        self.battery_value = Gtk.Label()
        self.battery_value.set_size_request(100, -1)
        self.battery_value.set_xalign(0.5)
        self.battery_value.set_yalign(0.5)
        self.battery_value.set_valign(Gtk.Align.CENTER)
        self.battery_box.pack_start(self.battery_value, False, False, 0)

        self.battery_charging = Gtk.Label()
        self.battery_charging.set_size_request(52, -1)
        self.battery_charging.set_xalign(0.0)
        self.battery_charging.set_yalign(0.5)
        self.battery_charging.set_valign(Gtk.Align.CENTER)
        self.battery_box.pack_start(self.battery_charging, False, False, 0)

        box.pack_start(self.battery_box, False, False, 0)
        self.set_battery("—")

        self.status = Gtk.Label(label="正在读取鼠标…")
        self.status.set_line_wrap(True)
        box.pack_start(self.status, False, False, 0)

        dpi_label = Gtk.Label()
        dpi_label.set_markup("<b>鼠标自身 DPI（当前已保存档位）</b>")
        box.pack_start(dpi_label, False, False, 0)

        self.dpi_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.dpi_box.set_halign(Gtk.Align.CENTER)
        self.dpi_box.set_homogeneous(True)
        box.pack_start(self.dpi_box, False, False, 0)

        self.dpi_edit_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.dpi_edit_box.set_halign(Gtk.Align.CENTER)
        self.dpi_value = Gtk.SpinButton.new_with_range(50, 26000, 50)
        self.dpi_value.set_numeric(True)
        self.dpi_value.set_value(800)
        self.dpi_edit_box.pack_start(self.dpi_value, False, False, 0)
        self.dpi_apply_button = Gtk.Button(label="写入当前档")
        self.dpi_apply_button.connect("clicked", self.dpi_value_clicked)
        self.dpi_edit_box.pack_start(self.dpi_apply_button, False, False, 0)
        self.default_dpi_button = Gtk.Button(label="官方七档")
        self.default_dpi_button.connect("clicked", self.default_dpi_clicked)
        self.dpi_edit_box.pack_start(self.default_dpi_button, False, False, 0)
        box.pack_start(self.dpi_edit_box, False, False, 0)

        self.polling_label = Gtk.Label()
        self.polling_label.set_markup("<b>鼠标回报率（Hz）</b>")
        box.pack_start(self.polling_label, False, False, 0)

        self.polling_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        self.polling_box.set_halign(Gtk.Align.CENTER)
        self.polling_box.set_homogeneous(True)
        box.pack_start(self.polling_box, False, False, 0)

        self.lod_label = Gtk.Label()
        self.lod_label.set_markup("<b>LOD（静默高度）</b>")
        box.pack_start(self.lod_label, False, False, 0)

        self.lod_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.lod_box.set_halign(Gtk.Align.CENTER)
        self.lod_box.set_homogeneous(True)
        box.pack_start(self.lod_box, False, False, 0)

        self.refresh_button = Gtk.Button(label="刷新")
        self.refresh_button.connect("clicked", lambda _: self.refresh())
        box.pack_end(self.refresh_button, False, False, 0)

        self.connect("destroy", self.on_destroy)
        GLib.timeout_add_seconds(5, self.auto_refresh)

    def set_battery(self, value, charging=False):
        self.battery_value.set_markup(
            '<span size="24000" weight="bold">'
            + GLib.markup_escape_text(value)
            + "</span>"
        )
        self.battery_charging.set_markup(
            '<span size="12000" weight="bold">· 充电中</span>' if charging else ""
        )

    def on_destroy(self, _):
        self.destroyed = True

    def auto_refresh(self):
        if not self.destroyed:
            self.refresh()
        return not self.destroyed

    def refresh(self):
        if self.backend_busy or self.destroyed:
            return
        self.backend_busy = True
        self.refresh_button.set_sensitive(False)
        self.update_control_sensitivity()
        if self.state is None:
            self.status.set_text("正在读取鼠标…")
        threading.Thread(target=self.refresh_worker, daemon=True).start()

    def refresh_worker(self):
        try:
            result = query()
            GLib.idle_add(self.refresh_done, result, None)
        except Exception as error:
            GLib.idle_add(self.refresh_done, None, str(error))

    def refresh_done(self, result, error):
        if self.destroyed:
            return False
        self.backend_busy = False
        self.refresh_button.set_sensitive(True)
        if error is not None:
            self.state = None
            self.set_battery("—")
            self.status.set_text(error)
            self.rebuild_dpi_buttons()
            self.rebuild_polling_buttons()
            self.rebuild_lod_buttons()
            return False
        self.state = result
        self.show_state()
        self.status.set_text("已连接 · " + result["transport"])
        return False

    def show_state(self):
        percent = self.state["percent"]
        battery_value = "未知" if percent is None else str(percent) + "%"
        self.set_battery(battery_value, self.state["charging"])
        self.rebuild_dpi_buttons()
        self.rebuild_polling_buttons()
        self.rebuild_lod_buttons()

    def rebuild_dpi_buttons(self):
        self.updating = True
        for child in self.dpi_box.get_children():
            self.dpi_box.remove(child)
        self.dpi_buttons = []
        group = None
        if self.state is not None:
            for index, (x_dpi, y_dpi) in enumerate(self.state["stages"]):
                label = str(x_dpi) if x_dpi == y_dpi else str(x_dpi) + " / " + str(y_dpi)
                button = Gtk.RadioButton.new_with_label_from_widget(group, label)
                if group is None:
                    group = button
                button.set_active(index == self.state["stage"])
                button.connect("toggled", self.dpi_toggled, index)
                self.dpi_box.pack_start(button, True, True, 0)
                button.show()
                self.dpi_buttons.append(button)
            if not self.dpi_value.has_focus():
                self.dpi_value.set_value(self.state["stages"][self.state["stage"]][0])
        self.updating = False
        self.update_control_sensitivity()

    def rebuild_polling_buttons(self):
        self.updating = True
        for child in self.polling_box.get_children():
            self.polling_box.remove(child)
        self.polling_buttons = []
        group = None
        if self.state is not None:
            current = self.state["polling_rate"]
            current_text = str(current) if current else "未知"
            self.polling_label.set_markup(
                "<b>鼠标回报率（当前 " + current_text + " Hz）</b>"
            )
            for hz in self.state["polling_rates"]:
                button = Gtk.RadioButton.new_with_label_from_widget(group, str(hz))
                if group is None:
                    group = button
                button.set_active(hz == current)
                button.connect("toggled", self.polling_toggled, hz)
                self.polling_box.pack_start(button, True, True, 0)
                button.show()
                self.polling_buttons.append(button)
        else:
            self.polling_label.set_markup("<b>鼠标回报率（Hz）</b>")
        self.updating = False
        self.update_control_sensitivity()

    def rebuild_lod_buttons(self):
        self.updating = True
        for child in self.lod_box.get_children():
            self.lod_box.remove(child)
        self.lod_buttons = []
        group = None
        for value, label in ((1, "1 mm"), (2, "2 mm（推荐）")):
            button = Gtk.RadioButton.new_with_label_from_widget(group, label)
            if group is None:
                group = button
            button.set_active(self.state is not None and self.state["lod"] == value)
            button.connect("toggled", self.lod_toggled, value)
            self.lod_box.pack_start(button, True, True, 0)
            button.show()
            self.lod_buttons.append(button)
        self.updating = False
        self.update_control_sensitivity()

    def update_control_sensitivity(self):
        for button in self.dpi_buttons + self.polling_buttons + self.lod_buttons:
            button.set_sensitive(not self.backend_busy)
        for control in (self.dpi_value, self.dpi_apply_button, self.default_dpi_button):
            control.set_sensitive(not self.backend_busy and self.state is not None)

    def dpi_toggled(self, button, index):
        if self.updating or self.backend_busy or not button.get_active() or self.state is None:
            return
        if index == self.state["stage"]:
            return
        self.backend_busy = True
        self.refresh_button.set_sensitive(False)
        self.update_control_sensitivity()
        self.status.set_text("正在切换鼠标 DPI…")
        product = self.state["product"]
        threading.Thread(target=self.dpi_worker, args=(index, product), daemon=True).start()

    def dpi_worker(self, index, product):
        try:
            result = set_stage(index, product)
            GLib.idle_add(self.dpi_done, result, None)
        except Exception as error:
            GLib.idle_add(self.dpi_done, None, str(error))

    def dpi_done(self, result, error):
        if self.destroyed:
            return False
        self.backend_busy = False
        self.refresh_button.set_sensitive(True)
        if error is not None:
            self.status.set_text(error)
            if self.state is not None:
                self.rebuild_dpi_buttons()
            return False
        self.state = result
        self.show_state()
        x_dpi, y_dpi = result["stages"][result["stage"]]
        text = str(x_dpi) if x_dpi == y_dpi else str(x_dpi) + " / " + str(y_dpi)
        self.status.set_text("已切换至 " + text + " DPI · 硬件回读成功")
        return False

    def dpi_value_clicked(self, _):
        if self.backend_busy or self.state is None:
            return
        values = [x for x, _ in self.state["stages"]]
        values[self.state["stage"]] = self.dpi_value.get_value_as_int()
        self.write_dpi_values(values)

    def default_dpi_clicked(self, _):
        if self.backend_busy or self.state is None:
            return
        self.write_dpi_values(DEFAULT_DPI)

    def write_dpi_values(self, values):
        self.backend_busy = True
        self.refresh_button.set_sensitive(False)
        self.update_control_sensitivity()
        self.status.set_text("正在写入鼠标 DPI 档位表…")
        product = self.state["product"]
        threading.Thread(target=self.dpi_write_worker, args=(values, product), daemon=True).start()

    def dpi_write_worker(self, values, product):
        try:
            result = set_dpi_stages(values, product)
            GLib.idle_add(self.dpi_write_done, result, None)
        except Exception as error:
            GLib.idle_add(self.dpi_write_done, None, str(error))

    def dpi_write_done(self, result, error):
        if self.destroyed:
            return False
        self.backend_busy = False
        self.refresh_button.set_sensitive(True)
        if error is not None:
            self.status.set_text(error)
            if self.state is not None:
                self.rebuild_dpi_buttons()
            return False
        self.state = result
        self.show_state()
        self.status.set_text("DPI 档位已写入 · 硬件回读成功")
        return False

    def polling_toggled(self, button, hz):
        if self.updating or self.backend_busy or not button.get_active() or self.state is None:
            return
        if hz == self.state["polling_rate"]:
            return
        self.backend_busy = True
        self.refresh_button.set_sensitive(False)
        self.update_control_sensitivity()
        self.status.set_text("正在切换鼠标回报率…")
        product = self.state["product"]
        threading.Thread(target=self.polling_worker, args=(hz, product), daemon=True).start()

    def polling_worker(self, hz, product):
        try:
            result = set_polling_rate(hz, product)
            GLib.idle_add(self.polling_done, result, None)
        except Exception as error:
            GLib.idle_add(self.polling_done, None, str(error))

    def polling_done(self, result, error):
        if self.destroyed:
            return False
        self.backend_busy = False
        self.refresh_button.set_sensitive(True)
        if error is not None:
            self.status.set_text(error)
            if self.state is not None:
                self.rebuild_polling_buttons()
            return False
        self.state = result
        self.show_state()
        self.status.set_text("已切换至 " + str(result["polling_rate"]) + " Hz · 硬件回读成功")
        return False

    def lod_toggled(self, button, value):
        if self.updating or self.backend_busy or not button.get_active() or self.state is None:
            return
        if value == self.state["lod"]:
            return
        self.backend_busy = True
        self.refresh_button.set_sensitive(False)
        self.update_control_sensitivity()
        self.status.set_text("正在切换鼠标 LOD…")
        product = self.state["product"]
        threading.Thread(target=self.lod_worker, args=(value, product), daemon=True).start()

    def lod_worker(self, value, product):
        try:
            result = set_lod(value, product)
            GLib.idle_add(self.lod_done, result, None)
        except Exception as error:
            GLib.idle_add(self.lod_done, None, str(error))

    def lod_done(self, result, error):
        if self.destroyed:
            return False
        self.backend_busy = False
        self.refresh_button.set_sensitive(True)
        if error is not None:
            self.status.set_text(error)
            if self.state is not None:
                self.rebuild_lod_buttons()
            return False
        self.state = result
        self.show_state()
        self.status.set_text("LOD 已切换至 " + str(result["lod"]) + " mm · 硬件回读成功")
        return False


class MouseApplication(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="local.metapanda.Mouse")
        self.window = None

    def do_activate(self):
        if self.window is None:
            self.window = MouseWindow(self)
            self.window.show_all()
            self.window.refresh()
        else:
            self.window.present()


if __name__ == "__main__":
    GLib.set_application_name("玄熊猫鼠标")
    GLib.set_prgname("local.metapanda.Mouse")
    MouseApplication().run(sys.argv)
