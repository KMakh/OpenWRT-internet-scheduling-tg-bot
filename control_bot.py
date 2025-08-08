import subprocess
import json
import os
import telebot
import threading, time
from telebot import types
from dataclasses import dataclass, asdict, field
from typing import Literal, Dict
import os

# Get config path from environment variable or use default
path = os.getenv('CONFIG_PATH', 'config.json')

@dataclass
class Config:
    host: str = "localhost"
    port: int = 22
    user: str = "root"
    password: str = "1"  # SSH password (optional, use SSH keys if empty)
    heartbeat_path: str = "/tmp/parentalcontrol_heartbeat"  # Path on router to store heartbeat
    heartbeat_interval: int = 1  # Minutes between heartbeat updates
    log_path: str = "/root/net_tracker.log"
    mode: Literal["ssh", "local"] = "ssh"
    firewall: Literal["nftables", "iptables"] = "nftables"
    token: str = ""
    devices: Dict[str, dict] = field(default_factory=lambda: {})
    temp_blocks: Dict[str, dict] = field(default_factory=lambda: {})  # MAC -> {unblock_time: timestamp}
    manual_blocks: Dict[str, bool] = field(default_factory=lambda: {})  # MAC -> True (manually blocked)
    schedules: Dict[str, list] = field(default_factory=lambda: {})  # MAC -> [schedule_rules]
    authenticated_users: list = field(default_factory=lambda: [])  # List of authenticated user IDs
    _path: str = None  # to store the config file path

    def __post_init__(self):
        # Ensure _path is set after init, else no saving
        if self._path is None:
            self._path = "config.json"

    def __setattr__(self, key, value):
        # Set the attribute first
        super().__setattr__(key, value)
        # Save config only if _path is set and attribute is not _path itself
        if key != "_path" and getattr(self, "_path", None):
            self.save(self._path)

    @classmethod
    def load(cls, path: str):
        if not os.path.exists(path):
            config = cls()
            config._path = path
            config.save(path)
            return config
        with open(path, 'r') as f:
            data = json.load(f)
            config = cls(**data)
            config._path = path
            return config

    def save(self, path: str):
        with open(path, 'w') as f:
            json.dump(asdict(self), f, indent=4)

class ParentalControlBot:
    def __init__(self, config: Config):
        self.config = config
        self.bot = telebot.TeleBot(config.token)
        self.auth_token = "356a192b7913b04c54574d18c28d46e6395428ab"
        self.setup_handlers()
        self.start_heartbeat()

    def setup_handlers(self):

        @self.bot.message_handler(commands=['start'])
        def send_welcome(message):
            user_id = message.from_user.id
            if user_id not in self.config.authenticated_users:
                self.bot.send_message(message.chat.id, "🔐 Please send the authentication token to access the bot.")
                return

            markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
            markup.add('📱 Show Devices', '📊 Device Status')
            markup.add('📋 Show Schedules', '⚙️ Settings')
            self.bot.send_message(message.chat.id, "🏠 Welcome to Parental Control Bot!\nChoose an option:", reply_markup=markup)

        @self.bot.message_handler(func=lambda m: m.from_user.id not in self.config.authenticated_users and m.text.strip() == self.auth_token)
        def authenticate_user(message):
            user_id = message.from_user.id
            # Add user to authenticated list and save to config
            authenticated_users = self.config.authenticated_users.copy()
            if user_id not in authenticated_users:
                authenticated_users.append(user_id)
                self.config.authenticated_users = authenticated_users

            # Delete the authentication message for security
            try:
                self.bot.delete_message(message.chat.id, message.message_id)
            except Exception:
                pass

            markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
            markup.add('📱 Show Devices', '📊 Device Status')
            markup.add('📋 Show Schedules', '⚙️ Settings')
            self.bot.send_message(message.chat.id, "✅ Authentication successful!\n🏠 Welcome to Parental Control Bot!\nChoose an option:", reply_markup=markup)

        @self.bot.message_handler(func=lambda m: m.from_user.id not in self.config.authenticated_users)
        def require_authentication(message):
            self.bot.send_message(message.chat.id, "🔐 Please send the authentication token to access the bot.")

        @self.bot.message_handler(func=lambda m: m.from_user.id in self.config.authenticated_users and m.text == '📱 Show Devices')
        def show_devices(message):
            self.update_devices()
            devices = self.config.devices

            if devices:
                # Table header with fixed-width columns
                table = "<b>{:<18} {:<20} {:<15}</b>\n".format("MAC Address", "Hostname", "Name")
                table += "─" * 55 + "\n"

                # Build inline keyboard for device selection
                markup = types.InlineKeyboardMarkup(row_width=2)

                for mac, info in devices.items():
                    display_mac = mac
                    display_hostname = info.get('hostname', '-') if info.get('hostname') else '-'
                    display_name = info.get('name', '-') if info.get('name') else '-'

                    table += "{:<18} {:<20} {:<15}\n".format(display_mac, display_hostname, display_name)

                    # Check if device is blocked from config data
                    is_blocked = False

                    # Check for temporary blocks
                    if mac in self.config.temp_blocks:
                        unblock_time = self.config.temp_blocks[mac].get("unblock_time", 0)
                        remaining = int(unblock_time - time.time())
                        if remaining > 0:
                            is_blocked = True
                        else:
                            # Remove expired temp block
                            temp_blocks = self.config.temp_blocks.copy()
                            temp_blocks.pop(mac, None)
                            self.config.temp_blocks = temp_blocks

                    # Check for manual blocks
                    if self.config.manual_blocks.get(mac, False):
                        is_blocked = True

                    # Create a selection button for each device with status icon
                    status_icon = "🚫" if is_blocked else "✅"
                    button_label = display_name if display_name != '-' else (display_hostname if display_hostname != '-' else mac)
                    button_label = f"{status_icon} {button_label}"

                    markup.add(types.InlineKeyboardButton(
                        button_label,
                        callback_data=f'select:{mac}'
                    ))

                self.bot.send_message(
                    message.chat.id,
                    f"<pre>{table}</pre>\n",
                    reply_markup=markup,
                    parse_mode="HTML"
                )
            else:
                success, dhcp_leases = self.run_command('cat /tmp/dhcp.leases')
                if success:
                    response = "📋 Raw DHCP Leases:\n" + dhcp_leases
                else:
                    response = "❌ No devices found. Error: " + dhcp_leases
                self.bot.send_message(message.chat.id, response)

        @self.bot.message_handler(func=lambda m: m.from_user.id in self.config.authenticated_users and m.text == '🚫 Block Device')
        def block_device_menu(message):
            self.update_devices()
            devices = self.config.devices
            if devices:
                markup = types.InlineKeyboardMarkup()
                for mac, info in devices.items():
                    hostname = info.get('hostname', 'Unknown')
                    markup.add(types.InlineKeyboardButton(f"🚫 {hostname} ({mac})", callback_data=f"block_{mac}"))
                self.bot.send_message(message.chat.id, "🚫 Select device to block:", reply_markup=markup)
            else:
                self.bot.send_message(message.chat.id, "❌ No devices found!")

        @self.bot.message_handler(func=lambda m: m.from_user.id in self.config.authenticated_users and m.text == '✅ Unblock Device')
        def unblock_device_menu(message):
            self.update_devices()
            devices = self.config.devices
            if devices:
                markup = types.InlineKeyboardMarkup()
                for mac, info in devices.items():
                    hostname = info.get('hostname', 'Unknown')
                    markup.add(types.InlineKeyboardButton(f"✅ {hostname} ({mac})", callback_data=f"unblock_{mac}"))
                self.bot.send_message(message.chat.id, "✅ Select device to unblock:", reply_markup=markup)
            else:
                self.bot.send_message(message.chat.id, "❌ No devices found!")

        @self.bot.message_handler(func=lambda m: m.from_user.id in self.config.authenticated_users and m.text == '📊 Device Status')
        def device_status(message):
            self.update_devices()
            devices = self.config.devices
            if devices:
                response = "📊 Device Status Overview:\n\n"
                online_count = 0
                blocked_count = 0
                for mac, info in devices.items():
                    if info.get('connected', False):
                        online_count += 1
                    if info.get('blocked', False):
                        blocked_count += 1

                response += f"🟢 Online devices: {online_count}\n"
                response += f"🔴 Offline devices: {len(devices) - online_count}\n"
                response += f"🚫 Blocked devices: {blocked_count}\n"
                response += f"📱 Total devices: {len(devices)}"
            else:
                response = "❌ No devices found!"
            self.bot.send_message(message.chat.id, response)

        @self.bot.message_handler(func=lambda m: m.from_user.id in self.config.authenticated_users and m.text == '⏰ Schedule Block')
        def schedule_block_menu(message):
            self.bot.send_message(message.chat.id, "⏰ Scheduling feature coming soon!")
            # TODO: Implement scheduling functionality

        @self.bot.message_handler(func=lambda m: m.from_user.id in self.config.authenticated_users and m.text == '📋 Show Schedules')
        def show_schedules(message):
            self.update_devices()  # Refresh device list
            schedules = self.config.schedules

            if not schedules:
                self.bot.send_message(message.chat.id, "📋 No schedules configured yet.\n\nUse '📱 Show Devices' → select a device → '➕ Add schedule' to create schedules.")
                return

            response = "📋 <b>Configured Schedules:</b>\n\n"

            for mac, schedule_rules in schedules.items():
                # Get device name for display
                device_name = "Unknown Device"
                if mac in self.config.devices:
                    info = self.config.devices[mac]
                    device_name = info.get('name', info.get('hostname', mac))
                    if not device_name or device_name == '-':
                        device_name = mac

                response += f"🔸 <b>{device_name}</b> ({mac})\n"

                if not schedule_rules:
                    response += "   No active schedules\n\n"
                    continue

                for i, rule in enumerate(schedule_rules, 1):
                    status = "✅ Active" if rule.get('active', True) else "❌ Inactive"
                    weekdays = rule.get('weekdays', [])
                    start_time = rule.get('start_time', 'N/A')
                    end_time = rule.get('end_time', 'N/A')

                    # Format weekdays nicely
                    if weekdays:
                        weekdays_str = ', '.join([day.capitalize() for day in weekdays])
                    else:
                        weekdays_str = "No days selected"

                    response += f"   {i}. {status}\n"
                    response += f"      📅 {weekdays_str}\n"
                    response += f"      ⏰ {start_time} - {end_time}\n"

                response += "\n"

            # Add management buttons
            markup = types.InlineKeyboardMarkup()
            markup.add(types.InlineKeyboardButton("📱 Manage Devices", callback_data="goto_devices"))
            # markup.add(types.InlineKeyboardButton("🔄 Refresh", callback_data="refresh_schedules"))

            self.bot.send_message(message.chat.id, response, reply_markup=markup, parse_mode="HTML")

        @self.bot.message_handler(func=lambda m: m.from_user.id in self.config.authenticated_users and m.text == '📈 Usage Stats')
        def usage_stats(message):
            self.bot.send_message(message.chat.id, "📈 Usage statistics coming soon!")
            # TODO: Implement usage statistics

        @self.bot.message_handler(func=lambda m: m.from_user.id in self.config.authenticated_users and m.text == '⚙️ Settings')
        def settings_menu(message):
            markup = types.InlineKeyboardMarkup()
            markup.add(types.InlineKeyboardButton("🔧 Firewall Settings", callback_data="settings_firewall"))
            markup.add(types.InlineKeyboardButton("🌐 Network Settings", callback_data="settings_network"))
            markup.add(types.InlineKeyboardButton("⏱️ Heartbeat Settings", callback_data="settings_heartbeat"))
            self.bot.send_message(message.chat.id, "⚙️ Settings Menu:", reply_markup=markup)

        @self.bot.callback_query_handler(func=lambda call: call.from_user.id in self.config.authenticated_users and call.data.startswith('block_') and not call.data.startswith('block_period:'))
        def handle_block_device(call):
            mac = call.data.replace('block_', '')
            self.block_mac(mac)

            # Mark as manual block
            manual_blocks = self.config.manual_blocks.copy()
            manual_blocks[mac] = True
            self.config.manual_blocks = manual_blocks

            # Update device status
            if mac in self.config.devices:
                devices = self.config.devices.copy()
                devices[mac]['blocked'] = True
                self.config.devices = devices

            hostname = self.config.devices.get(mac, {}).get('hostname', 'Unknown')
            self.bot.answer_callback_query(call.id, f"🚫 Blocked {hostname}")
            self.bot.send_message(call.message.chat.id, f"🚫 Device {hostname} ({mac}) has been blocked!")

        @self.bot.callback_query_handler(func=lambda call: call.from_user.id in self.config.authenticated_users and call.data.startswith('unblock_'))
        def handle_unblock_device(call):
            mac = call.data.replace('unblock_', '')
            self.unblock_mac(mac)

            # Remove manual block flag
            manual_blocks = self.config.manual_blocks.copy()
            manual_blocks.pop(mac, None)
            self.config.manual_blocks = manual_blocks

            # Update device status
            if mac in self.config.devices:
                devices = self.config.devices.copy()
                devices[mac]['blocked'] = False
                self.config.devices = devices

            hostname = self.config.devices.get(mac, {}).get('hostname', 'Unknown')
            self.bot.answer_callback_query(call.id, f"✅ Unblocked {hostname}")
            self.bot.send_message(call.message.chat.id, f"✅ Device {hostname} ({mac}) has been unblocked!")

        @self.bot.callback_query_handler(func=lambda call: call.from_user.id in self.config.authenticated_users and call.data.startswith('settings_'))
        def handle_settings(call):
            setting_type = call.data.replace('settings_', '')
            if setting_type == 'firewall':
                response = f"🔧 Current Firewall: {self.config.firewall}\n"
                response += f"🌐 Mode: {self.config.mode}\n"
                response += f"🏠 Host: {self.config.host}:{self.config.port}"
            elif setting_type == 'network':
                response = f"🌐 Network Settings:\n"
                response += f"Host: {self.config.host}\n"
                response += f"Port: {self.config.port}\n"
                response += f"User: {self.config.user}"
            elif setting_type == 'heartbeat':
                response = f"⏱️ Heartbeat Settings:\n"
                response += f"Interval: {self.config.heartbeat_interval} minutes\n"
                response += f"Path: {self.config.heartbeat_path}"
            else:
                response = "❌ Unknown setting"

            self.bot.answer_callback_query(call.id)
            self.bot.send_message(call.message.chat.id, response)

        @self.bot.callback_query_handler(func=lambda call: call.from_user.id in self.config.authenticated_users and call.data.startswith('select:'))
        def device_selected(call):
            mac = call.data[len('select:'):]
            if mac in self.config.devices:
                info = self.config.devices[mac]
                hostname = info.get('hostname', '-') if info.get('hostname') else '-'
                ip = info.get('ip', '-') if info.get('ip') else '-'
                name = info.get('name', '-') if info.get('name') else '-'
                if name == '-' or not name:
                    name = hostname if hostname != '-' else mac
            else:
                hostname = ip = name = '-'

            # Check if device is blocked from config data
            is_blocked = False
            temp_info = ""
            manual_info = ""

            # Check for temporary blocks
            if mac in self.config.temp_blocks:
                unblock_time = self.config.temp_blocks[mac].get("unblock_time", 0)
                remaining = int(unblock_time - time.time())
                if remaining > 0:
                    mins, secs = divmod(remaining, 60)
                    temp_info = f" ({mins}m {secs}s left)"
                    is_blocked = True
                else:
                    # Remove expired temp block
                    temp_blocks = self.config.temp_blocks.copy()
                    temp_blocks.pop(mac, None)
                    self.config.temp_blocks = temp_blocks

            # Check for manual blocks
            if self.config.manual_blocks.get(mac, False):
                manual_info = " (Manual)"
                is_blocked = True

            status = f"🚫 Blocked{temp_info}{manual_info}" if is_blocked else "✅ Allowed"

            # Get schedules for this device
            schedules = []
            if mac in self.config.schedules:
                for rule in self.config.schedules[mac]:
                    weekdays_str = ', '.join([day.capitalize() for day in rule['weekdays']])
                    schedules.append(f"{weekdays_str} {rule['start_time']}-{rule['end_time']}")

            markup = types.InlineKeyboardMarkup(row_width=3)
            if is_blocked:
                markup.add(types.InlineKeyboardButton("✅ Allow", callback_data=f'allow:{mac}'))
            else:
                markup.add(types.InlineKeyboardButton("🚫 Block", callback_data=f'block:{mac}'))
                markup.add(types.InlineKeyboardButton("⏰ Block for period", callback_data=f'block_period:{mac}'))

            # Schedule management buttons
            if schedules:
                for i, sched in enumerate(schedules):
                    markup.add(types.InlineKeyboardButton(f"❌ Delete schedule {i+1}: {sched}", callback_data=f'schedule_delete:{mac}:{i}'))
            markup.add(types.InlineKeyboardButton("➕ Add schedule", callback_data=f'schedule_set:{mac}'))
            # markup.add(types.InlineKeyboardButton("🔄 Refresh", callback_data=f'refresh_device:{mac}'))
            markup.add(types.InlineKeyboardButton("📝 Rename", callback_data=f'rename:{mac}'))
            markup.add(types.InlineKeyboardButton("🗑️ Delete Device", callback_data=f'delete_device:{mac}'))
            markup.add(types.InlineKeyboardButton("🔙 Back", callback_data='back_to_devices'))

            text = (
                f"<b>Selected Device:</b>\n\n"
                f"<b>Name:</b> {name}\n"
                f"<b>MAC:</b> {mac}\n"
                f"<b>Hostname:</b> {hostname}\n"
                f"<b>IP:</b> {ip}\n"
                f"<b>Status:</b> {status}\n\n"
                "Choose an action:"
            )
            try:
                self.bot.edit_message_text(
                    text,
                    call.message.chat.id,
                    call.message.message_id,
                    reply_markup=markup,
                    parse_mode="HTML"
                )
            except Exception as e:
                if hasattr(e, 'result') and 'message is not modified' in str(e):
                    pass
                else:
                    raise

        @self.bot.callback_query_handler(func=lambda call: call.from_user.id in self.config.authenticated_users and call.data.startswith('delete_device:'))
        def delete_device_callback(call):
            # Get the MAC address from the device selection callback data
            mac = call.data[len('delete_device:'):]

            if not mac or mac not in self.config.devices:
                self.bot.answer_callback_query(call.id, "❌ Device not found!")
                return
            # Remove the device from config
            devices = self.config.devices.copy()
            devices.pop(mac, None)
            self.config.devices = devices
            self.bot.answer_callback_query(call.id, f"🗑️ Device {mac} deleted!")

            # Refresh the device menu
            try:
                self.bot.delete_message(call.message.chat.id, call.message.message_id)
            except Exception:
                pass
            show_devices(call.message)



        @self.bot.callback_query_handler(func=lambda call: call.from_user.id in self.config.authenticated_users and call.data == 'back_to_devices')
        def back_to_devices(call):
            # Delete the previous device menu message before showing devices
            try:
                self.bot.delete_message(call.message.chat.id, call.message.message_id)
            except Exception:
                pass
            self.bot.answer_callback_query(call.id)
            show_devices(call.message)


        @self.bot.callback_query_handler(func=lambda call: call.from_user.id in self.config.authenticated_users and call.data.startswith('rename:'))
        def rename_device_callback(call):
            # Correctly parse MAC from callback data
            mac = call.data[len('rename:'):]
            self.bot.answer_callback_query(call.id)
            msg = self.bot.send_message(call.message.chat.id, f"Send new name for device with MAC {mac}:")
            def after_rename(m):
                try:
                    self.bot.delete_message(m.chat.id, msg.message_id)
                except Exception:
                    pass
                self.save_name_for_mac(m, mac, call.message)
                # Refresh the device menu
                call.data = f'select:{mac}'
                device_selected(call)
            self.bot.register_next_step_handler(msg, after_rename)

        @self.bot.callback_query_handler(func=lambda call: call.from_user.id in self.config.authenticated_users and call.data.startswith('block:'))
        def callback_block(call):
            # Correctly parse MAC from callback data
            mac = call.data[len('block:'):]
            self.block_mac(mac)

            # Mark as manual block
            manual_blocks = self.config.manual_blocks.copy()
            manual_blocks[mac] = True
            self.config.manual_blocks = manual_blocks

            if mac in self.config.devices:
                devices = self.config.devices.copy()
                devices[mac]['blocked'] = True
                self.config.devices = devices
            self.bot.answer_callback_query(call.id, f"Blocked {mac}")
            # Refresh the device menu
            call.data = f'select:{mac}'
            device_selected(call)

        @self.bot.callback_query_handler(func=lambda call: call.from_user.id in self.config.authenticated_users and call.data.startswith('allow:'))
        def callback_allow(call):
            # Correctly parse MAC from callback data
            mac = call.data[len('allow:'):]
            self.unblock_mac(mac)

            # Remove manual block flag
            manual_blocks = self.config.manual_blocks.copy()
            manual_blocks.pop(mac, None)
            self.config.manual_blocks = manual_blocks

            if mac in self.config.devices:
                devices = self.config.devices.copy()
                devices[mac]['blocked'] = False
                self.config.devices = devices
            self.bot.answer_callback_query(call.id, f"Allowed {mac}")
            # Refresh the device menu
            call.data = f'select:{mac}'
            device_selected(call)

        # Placeholder handlers for scheduling features
        @self.bot.callback_query_handler(func=lambda call: call.from_user.id in self.config.authenticated_users and call.data.startswith('block_period:'))
        def callback_block_period(call):
            # Correctly parse MAC from callback data (skip 'block_period:' prefix)
            mac = call.data[len('block_period:'):]
            self.bot.answer_callback_query(call.id)

            # Get device name for display
            device_name = "Unknown"
            if mac in self.config.devices:
                info = self.config.devices[mac]
                device_name = info.get('name', info.get('hostname', mac))

            msg = self.bot.send_message(call.message.chat.id, f"Send block duration in minutes for device {device_name} ({mac}):")
            def after_duration(m):
                try:
                    self.bot.delete_message(m.chat.id, msg.message_id)
                except Exception:
                    pass
                try:
                    self.bot.delete_message(m.chat.id, m.message_id)
                except Exception:
                    pass
                try:
                    minutes = int(m.text.strip())
                    if minutes <= 0:
                        raise ValueError
                except Exception:
                    self.bot.send_message(m.chat.id, "Invalid duration. Please enter a positive number.")
                    return

                # Block the device and save to config
                self.block_mac(mac)
                unblock_time = time.time() + minutes * 60

                # Save temporary block to config (don't mark as manual block)
                temp_blocks = self.config.temp_blocks.copy()
                temp_blocks[mac] = {"unblock_time": unblock_time}
                self.config.temp_blocks = temp_blocks

                # Update device blocked status
                if mac in self.config.devices:
                    devices = self.config.devices.copy()
                    devices[mac]['blocked'] = True
                    self.config.devices = devices

                # self.bot.send_message(call.message.chat.id, f"Blocked {device_name} for {minutes} minutes.")

                # Refresh the device menu
                call.data = f'select:{mac}'
                device_selected(call)
            self.bot.register_next_step_handler(msg, after_duration)

        @self.bot.callback_query_handler(func=lambda call: call.from_user.id in self.config.authenticated_users and call.data.startswith('schedule_set:'))
        def schedule_set_callback(call):
            # Correctly parse MAC from callback data
            mac = call.data[len('schedule_set:'):]
            self.bot.answer_callback_query(call.id)

            # Store MAC for this scheduling session
            self.schedule_session = {'mac': mac, 'days': []}

            day_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
            markup = types.InlineKeyboardMarkup(row_width=3)
            for i, d in enumerate(day_names):
                markup.add(types.InlineKeyboardButton(d, callback_data=f'sched_day:{mac}:{i}'))
            markup.add(types.InlineKeyboardButton("Done", callback_data=f'sched_days_done:{mac}'))
            self.bot.send_message(call.message.chat.id, "Select weekdays to block (press Done when finished):", reply_markup=markup)

        @self.bot.callback_query_handler(func=lambda call: call.from_user.id in self.config.authenticated_users and call.data.startswith('sched_day:'))
        def schedule_select_day(call):
            prefix, rest = call.data.split(':', 1)
            mac, day = rest.rsplit(':', 1)
            day = int(day)

            if not hasattr(self, 'schedule_session'):
                self.schedule_session = {'mac': mac, 'days': []}

            days = self.schedule_session['days']
            if day not in days:
                days.append(day)
            else:
                days.remove(day)

            day_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
            markup = types.InlineKeyboardMarkup(row_width=3)
            for i, d in enumerate(day_names):
                label = f"✅ {d}" if i in days else d
                markup.add(types.InlineKeyboardButton(label, callback_data=f'sched_day:{mac}:{i}'))
            markup.add(types.InlineKeyboardButton("Done", callback_data=f'sched_days_done:{mac}'))
            self.bot.edit_message_reply_markup(call.message.chat.id, call.message.message_id, reply_markup=markup)

        @self.bot.callback_query_handler(func=lambda call: call.from_user.id in self.config.authenticated_users and call.data.startswith('sched_days_done:'))
        def schedule_time_input(call):
            # Correctly parse MAC from callback data
            mac = call.data[len('sched_days_done:'):]
            if not hasattr(self, 'schedule_session') or not self.schedule_session.get('days'):
                self.bot.send_message(call.message.chat.id, "No days selected.")
                return

            self.bot.send_message(call.message.chat.id, "Send block interval as HH:MM-HH:MM (e.g. 22:00-07:00):")

            def after_time(m):
                try:
                    self.bot.delete_message(m.chat.id, m.message_id)
                except Exception:
                    pass

                try:
                    interval = m.text.strip()
                    start_time, end_time = interval.split('-')

                    # Validate time format
                    import datetime
                    datetime.datetime.strptime(start_time, '%H:%M')
                    datetime.datetime.strptime(end_time, '%H:%M')

                    days = self.schedule_session['days']
                    day_names = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']
                    weekdays = [day_names[d] for d in sorted(days)]

                    # Save schedule to config
                    schedules = self.config.schedules.copy()
                    if mac not in schedules:
                        schedules[mac] = []

                    schedule_rule = {
                        'weekdays': weekdays,
                        'start_time': start_time,
                        'end_time': end_time,
                        'active': True
                    }
                    schedules[mac].append(schedule_rule)
                    self.config.schedules = schedules

                    weekdays_str = ', '.join([day.capitalize() for day in weekdays])
                    # self.bot.send_message(m.chat.id, f"Schedule added: {weekdays_str} {start_time}-{end_time}")

                    # Clear session
                    if hasattr(self, 'schedule_session'):
                        delattr(self, 'schedule_session')

                    # Refresh the device menu
                    call.data = f'select:{mac}'
                    device_selected(call)

                except Exception as e:
                    self.bot.send_message(m.chat.id, "Invalid format. Please use HH:MM-HH:MM.")
                    if hasattr(self, 'schedule_session'):
                        delattr(self, 'schedule_session')

            self.bot.register_next_step_handler_by_chat_id(call.message.chat.id, after_time)

        @self.bot.callback_query_handler(func=lambda call: call.from_user.id in self.config.authenticated_users and call.data.startswith('schedule_delete:'))
        def schedule_delete_callback(call):
            prefix, rest = call.data.split(':', 1)
            mac, idx = rest.rsplit(':', 1)
            idx = int(idx)

            # Remove the schedule from config
            if mac in self.config.schedules and len(self.config.schedules[mac]) > idx:
                schedules = self.config.schedules.copy()
                schedules[mac].pop(idx)
                if not schedules[mac]:  # Remove empty list
                    schedules.pop(mac)
                self.config.schedules = schedules
                self.bot.answer_callback_query(call.id, "Schedule deleted.")
            else:
                self.bot.answer_callback_query(call.id, "Schedule not found.")

            # Refresh the device menu
            call.data = f'select:{mac}'
            device_selected(call)

        @self.bot.callback_query_handler(func=lambda call: call.from_user.id in self.config.authenticated_users and call.data == 'goto_devices')
        def goto_devices_callback(call):
            self.bot.answer_callback_query(call.id)
            # Simulate clicking the "📱 Show Devices" button
            show_devices(call.message)

        # Reject all unauthenticated callback queries
        @self.bot.callback_query_handler(func=lambda call: call.from_user.id not in self.config.authenticated_users)
        def require_auth_callback(call):
            self.bot.answer_callback_query(call.id, "🔐 Authentication required!")

        # @self.bot.callback_query_handler(func=lambda call: call.data == 'refresh_schedules')
        # def refresh_schedules_callback(call):
        #     self.bot.answer_callback_query(call.id)
        #     # Simulate clicking the "📋 Show Schedules" button
        #     from types import SimpleNamespace
        #     fake_message = SimpleNamespace()
        #     fake_message.chat = call.message.chat
        #     fake_message.text = '📋 Show Schedules'
        #     show_schedules(fake_message)

        # @self.bot.callback_query_handler(func=lambda call: call.data.startswith('refresh_device:'))
        # def refresh_device_menu(call):
        #     mac = call.data.split(':', 1)[1]
        #     self.bot.answer_callback_query(call.id)
        #     call.data = f'select:{mac}'
        #     device_selected(call)

    def save_name_for_mac(self, message, mac, device_message=None):
        """Save device name to config.json in devices[mac]['name']"""
        name = message.text.strip()

        # Update device name in config
        if mac in self.config.devices:
            devices = self.config.devices.copy()
            devices[mac]['name'] = name
            self.config.devices = devices
        else:
            # Create new device entry if doesn't exist
            devices = self.config.devices.copy()
            devices[mac] = {'name': name}
            self.config.devices = devices

        # Delete the user's message with the new name
        try:
            self.bot.delete_message(message.chat.id, message.message_id)
        except Exception:
            pass

    def run_command(self, command):
        if self.config.mode == 'ssh':
            # Build SSH command
            if self.config.password:
                # Use sshpass for password authentication
                ssh_command = [
                    "sshpass", "-p", self.config.password,
                    "ssh",
                    "-o", "StrictHostKeyChecking=no",
                    "-o", "UserKnownHostsFile=/dev/null",
                    "-p", str(self.config.port),
                    f"{self.config.user}@{self.config.host}",
                    command
                ]
            else:
                # Use SSH key authentication (default behavior)
                ssh_command = [
                    "ssh",
                    "-o", "StrictHostKeyChecking=no",
                    "-o", "UserKnownHostsFile=/dev/null",
                    "-p", str(self.config.port),
                    f"{self.config.user}@{self.config.host}",
                    command
                ]

            result = subprocess.run(ssh_command, capture_output=True, text=True)
            if result.returncode == 0:
                return True, result.stdout
            else:
                return False, result.stderr
        return False, f"Command execution not implemented for mode: {self.config.mode}"

    def update_devices(self):
        _, result = self.run_command('cat /tmp/dhcp.leases')
        if _:
            # Get current devices
            devices = self.config.devices.copy()  # Create a copy to modify
            new_devices = self.parse_leases(result)
            # Update the current devices with new ones
            for mac in new_devices:
                if mac in devices:
                    devices[mac]["ip"] = new_devices[mac]["ip"]
                    devices[mac]["hostname"] = new_devices[mac]["hostname"]
                else:
                    devices[mac] = new_devices[mac]
            # Set the updated devices back to config to trigger __setattr__
            self.config.devices = devices
            self.update_connection()
        else:
            print("Failed to update devices:", result)

    def update_connection(self):
        _, arp_table = self.run_command('ip neigh show')
        if _:
            devices = self.config.devices.copy()
            for mac, device in devices.items():
                ip = device["ip"]
                for line in arp_table.splitlines():
                    if ip in line and "REACHABLE" in line:
                        self.config.devices[mac]["connected"] = True
                        break
                else:
                    self.config.devices[mac]["connected"] = False
        else:
            print("Failed to parse ARP table:", arp_table)


    def parse_leases(self, leases_output):
        devices = {}
        for line in leases_output.splitlines():
            parts = line.split()
            if len(parts) >= 3:
                ip = parts[2]
                mac = parts[1]
                host = parts[3] if len(parts) > 3 else ""
                devices[mac] = {"ip": ip, "hostname": host, "connected": True}
        return devices

    def heartbeat_check(self):
        """Update timestamp file on router to signal alive status."""
        timestamp_cmd = f'date +%s > {self.config.heartbeat_path}'
        self.run_command(timestamp_cmd)

    def sync_router_logs(self):
        success, log_data = self.run_command(f'cat {self.config.log_path}')
        if not success:
            print("Failed to read log file:", log_data)
            return
        # After retrieving the log, clear it on the router
        self.run_command(f'> {self.config.log_path}')
        # Parse log lines and assign to devices
        for line in log_data.splitlines():
            parts = line.split('|')
            if len(parts) < 4:
                continue
            timestamp = parts[0].strip()
            event_type = parts[1].strip().strip('[]')
            ip_or_event = parts[2].strip()
            detail = parts[3].strip()
            # DNS events: ip is parts[2], domain is parts[3]
            if event_type == "DNS":
                ip = ip_or_event
                # Find device by IP
                for mac, device in self.config.devices.items():
                    if device.get("ip") == ip:
                        dns_logs = device.setdefault("dns_logs", [])
                        dns_logs.append({
                            "timestamp": timestamp,
                            "domain": detail
                        })
            # WIFI events: event is parts[2], mac is parts[3]
            elif event_type == "WIFI":
                mac = detail
                if mac in self.config.devices:
                    wifi_logs = self.config.devices[mac].setdefault("wifi_logs", [])
                    wifi_logs.append({
                        "timestamp": timestamp,
                        "event": ip_or_event  # AP-STA-DISCONNECTED etc.
                    })

            self.config.devices = self.config.devices  # triggers __setattr__ and save


    def start_heartbeat(self):
        """Send heartbeat periodically."""
        def loop():
            while True:
                self.heartbeat_check()
                self.setup_pcbot_chain()
                self.check_and_apply_schedules()  # Check schedules every heartbeat
                # self.sync_router_logs()
                time.sleep(self.config.heartbeat_interval * 60)
        threading.Thread(target=loop, daemon=True).start()
    def setup_pcbot_chain(self):
        if self.config.firewall == "nftables":
            # Создаём цепочку pcbot, если её нет
            self.run_command(f"nft list table inet pcbot >/dev/null 2>&1 || nft add table inet pcbot")
            # Добавляем jump в fw4/forward, если его нет
            self.run_command(f"nft list chain inet pcbot forward >/dev/null 2>&1 || nft add chain inet pcbot forward '{{ type filter hook forward priority 0; policy accept; }}'")


    def block_mac(self, mac):
        if self.config.firewall == "nftables":
            cmd = f"nft list chain inet pcbot forward | grep 'ether saddr {mac} drop' || nft add rule inet pcbot forward ether saddr {mac} drop"
        elif self.config.firewall == "iptables":
            cmd = f'iptables -I FORWARD -m mac --mac-source {mac} -j DROP'
        else:
            print(f"Unsupported firewall type: {self.config.firewall}")
            return
        self.run_command(cmd)

    def unblock_mac(self, mac):
        if self.config.firewall == "nftables":
            cmd = f"nft delete rule inet pcbot forward handle $(nft -a list chain inet pcbot forward | grep '{mac}' | awk '{{{{print $NF}}}}')"
        elif self.config.firewall == "iptables":
            cmd = f'iptables -D FORWARD -m mac --mac-source {mac} -j DROP'
        else:
            print(f"Unsupported firewall type: {self.config.firewall}")
            return
        self.run_command(cmd)

    def check_and_apply_schedules(self):
        """Check config.json for time-based blocks/unblocks and apply them"""
        import datetime
        # Ensure all manually blocked devices are actually blocked
        for mac in self.config.manual_blocks:
            self.block_mac(mac)

        current_time = datetime.datetime.now()
        current_day = current_time.strftime('%a').lower()  # mon, tue, etc.
        current_time_str = current_time.strftime('%H:%M')

        # Check temporary blocks
        expired_temp_blocks = []
        for mac, temp_block in self.config.temp_blocks.items():
            unblock_time = temp_block.get("unblock_time", 0)
            if time.time() >= unblock_time:
                # Time to unblock
                self.unblock_mac(mac)
                expired_temp_blocks.append(mac)
                # Update device status
                if mac in self.config.devices:
                    devices = self.config.devices.copy()
                    devices[mac]['blocked'] = False
                    self.config.devices = devices
                print(f"Auto-unblocked {mac} (temp block expired)")

        # Remove expired temp blocks
        if expired_temp_blocks:
            temp_blocks = self.config.temp_blocks.copy()
            for mac in expired_temp_blocks:
                temp_blocks.pop(mac, None)
            self.config.temp_blocks = temp_blocks

        # Check schedules
        for mac, schedule_rules in self.config.schedules.items():
            device_should_be_blocked = False

            for rule in schedule_rules:
                if not rule.get('active', True):
                    continue

                weekdays = rule.get('weekdays', [])
                start_time = rule.get('start_time', '')
                end_time = rule.get('end_time', '')

                # For overnight schedules, we need to check both current day and previous day
                should_check_schedule = False

                if current_day in weekdays:
                    # Current day is in schedule
                    should_check_schedule = True
                else:
                    # Check if this might be an overnight schedule from yesterday
                    start = datetime.datetime.strptime(start_time, '%H:%M').time()
                    end = datetime.datetime.strptime(end_time, '%H:%M').time()

                    if start > end:  # This is an overnight schedule
                        # Get yesterday's day name
                        yesterday = (current_time - datetime.timedelta(days=1)).strftime('%a').lower()
                        if yesterday in weekdays:
                            should_check_schedule = True

                if should_check_schedule:
                    # Check if current time is within block period
                    if self._is_time_in_range(current_time_str, start_time, end_time):
                        device_should_be_blocked = True
                        break

            # Check current block status
            success, output = self.run_command(f"nft list ruleset")
            is_currently_blocked = success and f"ether saddr {mac} drop" in output
            # Apply changes if needed
            if device_should_be_blocked and not is_currently_blocked:
                # Should be blocked but isn't
                self.block_mac(mac)
                if mac in self.config.devices:
                    devices = self.config.devices.copy()
                    devices[mac]['blocked'] = True
                    self.config.devices = devices
                print(f"Auto-blocked {mac} (schedule)")
            elif not device_should_be_blocked and is_currently_blocked:
                # Check if it's not a manual block or temp block
                if mac not in self.config.temp_blocks and not self.config.manual_blocks.get(mac, False):
                    # Should not be blocked and no temp block and no manual block - unblock
                    self.unblock_mac(mac)
                    if mac in self.config.devices:
                        devices = self.config.devices.copy()
                        devices[mac]['blocked'] = False
                        self.config.devices = devices
                    print(f"Auto-unblocked {mac} (schedule ended)")

    def _is_time_in_range(self, current_time, start_time, end_time):
        """Check if current_time is within start_time and end_time range"""
        from datetime import datetime

        current = datetime.strptime(current_time, '%H:%M').time()
        start = datetime.strptime(start_time, '%H:%M').time()
        end = datetime.strptime(end_time, '%H:%M').time()

        if start <= end:
            # Same day range (e.g., 09:00-17:00)
            return start <= current <= end
        else:
            # Overnight range (e.g., 22:00-07:00)
            return current >= start or current <= end

    def run(self):
        self.bot.polling()


if __name__ == "__main__":
    config = Config.load(path)
    bot = ParentalControlBot(config)
    bot.run()
