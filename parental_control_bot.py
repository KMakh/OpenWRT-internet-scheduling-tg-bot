import subprocess
import telebot
import re
import json
import os
from telebot import types
import threading
import time

NFT_SCHEDULES_FILE = 'nft_schedules.json'

def run_command(cmd):
    """Run a shell command and return output and success status"""
    try:
        output = subprocess.getoutput(cmd)
        return True, output
    except Exception as e:
        return False, str(e)

def load_nft_schedules():
    if os.path.exists(NFT_SCHEDULES_FILE):
        with open(NFT_SCHEDULES_FILE, 'r') as f:
            return json.load(f)
    return {}

def save_nft_schedules(schedules):
    with open(NFT_SCHEDULES_FILE, 'w') as f:
        json.dump(schedules, f)

TOKEN = '7982992426:AAEl84T7uUq9M3lMtVBUVHJOyxPX5NHlbqc'
AUTHORIZED_USERS = ['123456789']  # Replace with your Telegram user ID
bot = telebot.TeleBot(TOKEN)

def get_ap_interfaces():
    output = subprocess.getoutput("iw dev")
    interfaces = []
    current_iface = None

    for line in output.splitlines():
        line = line.strip()
        if line.startswith("Interface"):
            current_iface = line.split()[1]
        elif line.startswith("type") and "AP" in line:
            if current_iface:
                interfaces.append(current_iface)
    return interfaces

ifes = get_ap_interfaces()

MAC_NAMES_FILE = 'mac_names.json'

def load_mac_names():
    try:
        with open(MAC_NAMES_FILE, 'r') as f:
            return json.load(f)
    except Exception:
        return {}

def save_mac_names(mac_names):
    with open(MAC_NAMES_FILE, 'w') as f:
        json.dump(mac_names, f)

mac_names = load_mac_names()

@bot.message_handler(commands=['start'])
def send_welcome(message):
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.add('Show Devices')

def get_dhcp_leases():
    leases = {}
    try:
        with open("/tmp/dhcp.leases", "r") as f:
            for line in f:
                parts = line.strip().split()
                if len(parts) >= 4:
                    mac = parts[1].lower()
                    ip = parts[2]
                    hostname = parts[3]
                    leases[mac] = (ip, hostname)
    except Exception as e:
        print("Error reading dhcp.leases:", e)
    return leases

def get_device_info(mac):
    """Return (ip, hostname) for a given MAC address from DHCP leases, or ('-', '-') if not found."""
    mac_lower = mac.lower()
    dhcp = get_dhcp_leases()
    return dhcp.get(mac_lower, ('-', '-'))


@bot.message_handler(func=lambda m: m.text == 'Show Devices')
def show_devices(message):
    device_list = []
    # dhcp = get_dhcp_leases()  # No longer needed here

    # Table header with fixed-width columns, add "Name" column
    table = "<b>{:<18} {:<20} {:<15} {:<15}</b>\n".format("MAC Address", "Hostname", "IP Address", "Name")
    table += "─" * 70 + "\n"

    # Build inline keyboard for device selection
    markup = types.InlineKeyboardMarkup(row_width=3)

    for iface in ifes:
        devices = subprocess.getoutput(f"iw dev {iface} station dump | grep Station | awk '{{print $2}}'").splitlines()
        for mac in devices:
            ip, hostname = get_device_info(mac)
            display_mac = mac
            display_hostname = hostname if hostname != '-' else '-'
            display_ip = ip if ip != '-' else '-'
            display_name = mac_names.get(mac, '-')
            table += "{:<18} {:<20} {:<15} {:<15}\n".format(display_mac, display_hostname, display_ip, display_name)

            # Create a selection button for each device (now only MAC in callback_data)
            button_label = f"{display_name}" if display_name != '-' else (display_hostname if display_hostname != '-' else display_mac[:8])
            if button_label != display_mac[:8]:
                button_label += f" ({display_mac[:8]})"

            markup.add(types.InlineKeyboardButton(
                button_label,
                callback_data=f'select:{mac}'
            ))

    if markup.keyboard:
        bot.send_message(
            message.chat.id,
            f"<pre>{table}</pre>\n",
            reply_markup=markup,
            parse_mode="HTML"
        )
    else:
        bot.send_message(message.chat.id, "No connected devices found.")

def block_mac(mac, call, weekdays=None, start_time=None, stop_time=None):
    # For immediate block (no schedule)
    if not weekdays or not start_time or not stop_time:
        # Add nftables rule to block this MAC
        cmd = f"nft add rule inet filter forward ether saddr {mac} drop"
        success, output = run_command(cmd)
        if success:
            # Save to nft_schedules for UI (immediate block)
            nft_schedules.setdefault(mac, []).append({
                'type': 'immediate',
                'handle': None  # We could parse handle if needed
            })
            save_nft_schedules(nft_schedules)
            if getattr(call, 'id', None) is not None:
                bot.answer_callback_query(call.id, f"Blocked internet for {mac}")
        else:
            if getattr(call, 'id', None) is not None:
                bot.answer_callback_query(call.id, f"Failed to block: {output}")
        device_selected(type('obj', (object,), {'data': f'select:{mac}', 'message': call.message, 'id': call.id if getattr(call, 'id', None) is not None else None})())
        return
    # For scheduled block
    # Save schedule to nft_schedules and rely on an external cron or timer to apply/remove
    rule = {
        'type': 'schedule',
        'weekdays': weekdays,
        'start_time': start_time,
        'stop_time': stop_time
    }
    # Prevent duplicate
    if mac in nft_schedules and rule in nft_schedules[mac]:
        if getattr(call, 'id', None) is not None:
            bot.answer_callback_query(call.id, "This schedule already exists.")
        return
    nft_schedules.setdefault(mac, []).append(rule)
    save_nft_schedules(nft_schedules)
    if getattr(call, 'id', None) is not None:
        bot.answer_callback_query(call.id, f"Scheduled block for {mac}")
    device_selected(type('obj', (object,), {'data': f'select:{mac}', 'message': call.message, 'id': call.id if getattr(call, 'id', None) is not None else None})())

@bot.callback_query_handler(func=lambda call: call.data.startswith('block:'))
def callback_block(call):
    mac = call.data.split(':', 1)[1]
    block_mac(mac, call)

@bot.callback_query_handler(func=lambda call: call.data.startswith('allow:'))
def callback_allow(call):
    mac = call.data[len('allow:'):]

    # Remove all nft rules for this MAC (immediate blocks)
    run_command(f"nft delete rule inet filter forward ether saddr {mac} drop")
    # Remove from nft_schedules
    if mac in nft_schedules:
        nft_schedules[mac] = [r for r in nft_schedules[mac] if r.get('type') != 'immediate']
        if not nft_schedules[mac]:
            nft_schedules.pop(mac)
        save_nft_schedules(nft_schedules)
    if getattr(call, 'id', None) is not None:
        bot.answer_callback_query(call.id, f"Allowed internet for {mac}")
    device_selected(type('obj', (object,), {'data': f'select:{mac}', 'message': call.message, 'id': call.id})())

@bot.callback_query_handler(func=lambda call: call.data.startswith('select:'))
def device_selected(call):
    mac = call.data[len('select:'):]
    ip, hostname = get_device_info(mac)
    hostname = hostname if hostname else '-'
    ip = ip if ip else '-'
    name = mac_names.get(mac, hostname)
    if name == '-' or not name:
        name = hostname if hostname != '-' else mac

    # Check if device is currently blocked (immediate block)
    # Use nft list ruleset to check
    is_blocked = False
    success, output = run_command(f"nft list ruleset")
    if success and f"ether saddr {mac} drop" in output:
        is_blocked = True
    temp_info = ""
    if mac in temp_blocked_macs:
        remaining = int(temp_blocked_macs[mac] - time.time())
        if remaining > 0:
            mins, secs = divmod(remaining, 60)
            temp_info = f" ({mins}m {secs}s left)"
        else:
            temp_blocked_macs.pop(mac, None)
    status = f"🚫 Blocked{temp_info}" if is_blocked else "✅ Allowed"

    # Gather all schedule rules for this MAC from nft_schedules
    schedules = []
    if mac in nft_schedules:
        for rule in nft_schedules[mac]:
            if rule.get('type') == 'schedule':
                schedules.append(f"{rule['weekdays']} {rule['start_time']}-{rule['stop_time']}")

    markup = types.InlineKeyboardMarkup(row_width=3)
    if is_blocked:
        markup.add(types.InlineKeyboardButton("✅ Allow", callback_data=f'allow:{mac}'))
    else:
        markup.add(types.InlineKeyboardButton("🚫 Block", callback_data=f'block:{mac}'))
        markup.add(types.InlineKeyboardButton("⏰ Block for period", callback_data=f'block_period:{mac}'))
    if schedules:
        for i, sched in enumerate(schedules):
            markup.add(types.InlineKeyboardButton(f"❌ Delete schedule {i+1}: {sched}", callback_data=f'schedule_delete:{mac}:{i}'))
    markup.add(types.InlineKeyboardButton("➕ Add schedule", callback_data=f'schedule_set:{mac}'))
    markup.add(types.InlineKeyboardButton("🔄 Refresh", callback_data=f'refresh_device:{mac}'))
    markup.add(types.InlineKeyboardButton("📝 Rename", callback_data=f'rename:{mac}'))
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
        bot.edit_message_text(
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

@bot.callback_query_handler(func=lambda call: call.data == 'back_to_devices')
def back_to_devices(call):
    bot.answer_callback_query(call.id)
    show_devices(call.message)

@bot.callback_query_handler(func=lambda call: call.data.startswith('rename:'))
def rename_device_callback(call):
    mac = call.data.split(':', 1)[1]
    bot.answer_callback_query(call.id)
    msg = bot.send_message(call.message.chat.id, f"Send new name for device with MAC {mac}:")
    def after_rename(m):
        try:
            bot.delete_message(m.chat.id, msg.message_id)
        except Exception:
            pass
        save_name_for_mac(m, mac, call.message)
    bot.register_next_step_handler(msg, after_rename)

# Overwrite save_name_for_mac to update menu after renaming
def save_name_for_mac(message, mac, device_message=None):
    name = message.text.strip()
    mac_names[mac] = name
    save_mac_names(mac_names)

    # Delete the user's message with the new name
    try:
        bot.delete_message(message.chat.id, message.message_id)
    except Exception:
        pass

    if device_message:
        # Only update the device menu after renaming, no confirmation message
        device_selected(type('obj', (object,), {'data': f'select:{mac}', 'message': device_message, 'id': None})())
    else:
        pass  # No confirmation message if not from menu

temp_blocked_macs = {}  # mac: unblock_timestamp

@bot.callback_query_handler(func=lambda call: call.data.startswith('block_period:'))
def callback_block_period(call):
    mac = call.data.split(':', 1)[1]
    bot.answer_callback_query(call.id)
    msg = bot.send_message(call.message.chat.id, f"Send block duration in minutes for device {mac}:")
    def after_duration(m):
        try:
            bot.delete_message(m.chat.id, msg.message_id)
        except Exception:
            pass
        try:
            bot.delete_message(m.chat.id, m.message_id)
        except Exception:
            pass
        try:
            minutes = int(m.text.strip())
            if minutes <= 0:
                raise ValueError
        except Exception:
            bot.send_message(m.chat.id, "Invalid duration. Please enter a positive number.")
            return
        # Block the device using nft
        cmd = f"nft add rule inet filter forward ether saddr {mac} drop"
        run_command(cmd)
        temp_blocked_macs[mac] = time.time() + minutes * 60
        bot.send_message(call.message.chat.id, f"Blocked {mac} for {minutes} minutes.")
        # Start timer to unblock
        t = threading.Timer(
            minutes * 60,
            lambda: (
                callback_allow(type('obj', (object,), {
                    'data': f'allow:{mac}',
                    'message': call.message,
                    'id': None
                })()),
                temp_blocked_macs.pop(mac, None)
            )
        )
        t.start()
        device_selected(type('obj', (object,), {'data': f'select:{mac}', 'message': call.message, 'id': call.id})())
    bot.register_next_step_handler(msg, after_duration)

scheduled_blocks = {}

@bot.callback_query_handler(func=lambda call: call.data.startswith('schedule_set:'))
def schedule_set(call):
    _, mac = call.data.split(':', 1)
    schedule_block_start(type('obj', (object,), {'data': f'schedule_block:{mac}', 'message': call.message, 'id': call.id})())

@bot.callback_query_handler(func=lambda call: call.data.startswith('schedule_block:'))
def schedule_block_start(call):
    _, mac = call.data.split(':', 1)
    bot.answer_callback_query(call.id)
    scheduled_blocks[mac] = {'days': []}
    day_names = ["Mon","Tue","Wed","Thu","Fri","Sat","Sun"]
    markup = types.InlineKeyboardMarkup(row_width=3)
    for i, d in enumerate(day_names):
        markup.add(types.InlineKeyboardButton(d, callback_data=f'sched_day:{mac}:{i}'))
    markup.add(types.InlineKeyboardButton("Done", callback_data=f'sched_days_done:{mac}'))
    bot.send_message(call.message.chat.id, "Select weekdays to block (press Done when finished):", reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('sched_day:'))
def schedule_block_select_day(call):
    prefix, rest = call.data.split(':', 1)
    mac, day = rest.rsplit(':', 1)
    day = int(day)
    if mac not in scheduled_blocks:
        scheduled_blocks[mac] = {'days': []}
    days = scheduled_blocks[mac]['days']
    if day not in days:
        days.append(day)
    else:
        days.remove(day)
    scheduled_blocks[mac]['days'] = days
    day_names = ["Mon","Tue","Wed","Thu","Fri","Sat","Sun"]
    markup = types.InlineKeyboardMarkup(row_width=3)
    for i, d in enumerate(day_names):
        label = f"✅ {d}" if i in days else d
        markup.add(types.InlineKeyboardButton(label, callback_data=f'sched_day:{mac}:{i}'))
    markup.add(types.InlineKeyboardButton("Done", callback_data=f'sched_days_done:{mac}'))
    bot.edit_message_reply_markup(call.message.chat.id, call.message.message_id, reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith('sched_days_done:'))
def schedule_block_time(call):
    mac = call.data.split(':', 1)[1]
    scheduled_blocks[mac] = {'days': scheduled_blocks.get(mac, {'days': []})['days']}
    bot.send_message(call.message.chat.id, "Send block interval as HH:MM-HH:MM (e.g. 22:00-07:00):")
    def after_time(m):
        try:
            bot.delete_message(m.chat.id, m.message_id)
        except Exception:
            pass
        try:
            if mac not in scheduled_blocks or not scheduled_blocks[mac]['days']:
                bot.send_message(m.chat.id, "No days selected.")
                return
            interval = m.text.strip()
            start, end = interval.split('-')
            import datetime
            datetime.datetime.strptime(start, '%H:%M')
            datetime.datetime.strptime(end, '%H:%M')
            days = scheduled_blocks[mac]['days']
            day_names = ['mon','tue','wed','thu','fri','sat','sun']
            weekdays = ' '.join(day_names[d] for d in sorted(days))
            block_mac(mac, type('obj', (object,), {'id': None, 'message': call.message}), weekdays, start, end)
            scheduled_blocks.pop(mac, None)
            return
        except Exception as e:
            bot.send_message(m.chat.id, "Invalid format. Please use HH:MM-HH:MM.")
            scheduled_blocks.pop(mac, None)
            return
    bot.register_next_step_handler_by_chat_id(call.message.chat.id, after_time)

# --- Schedule submenu handlers ---
@bot.callback_query_handler(func=lambda call: call.data.startswith('schedule_menu:'))
def schedule_menu(call):
    mac = call.data.split(':', 1)[1]
    rule_name = f"BLOCK MAC {mac}"
    # Find all schedule rules for this MAC
    success, output = run_command(f"uci show firewall | grep \"name='{rule_name}'\"")
    schedules = []
    idxs = []
    if success and output:
        for line in output.splitlines():
            match = re.search(r"firewall\.@rule\[(\d+)\]", line)
            if match:
                idx = match.group(1)
                weekdays = run_command(f"uci get firewall.@rule[{idx}].weekdays")[1]
                start = run_command(f"uci get firewall.@rule[{idx}].start_time")[1]
                stop = run_command(f"uci get firewall.@rule[{idx}].stop_time")[1]
                if weekdays and start and stop:
                    schedules.append(f"{weekdays} {start}-{stop}")
                    idxs.append(idx)
    # Always show the full MAC and, if available, the device name
    device_name = mac_names.get(mac, None)
    if device_name and device_name != '-':
        header = f"<b>Schedule Management for {device_name} ({mac})</b>\n"
    else:
        header = f"<b>Schedule Management for {mac}</b>\n"
    text = header
    if schedules:
        text += "\nCurrent schedule blocks:\n"
        for i, sched in enumerate(schedules):
            text += f"{i+1}. {sched}\n"
    else:
        text += "\nNo schedule blocks set.\n"
    markup = types.InlineKeyboardMarkup(row_width=3)
    # Add delete buttons for each schedule
    for i, idx in enumerate(idxs):
        markup.add(types.InlineKeyboardButton(f"❌ Delete {i+1}", callback_data=f'schedule_delete:{mac}:{idx}'))
    markup.add(types.InlineKeyboardButton("➕ Add schedule", callback_data=f'schedule_set:{mac}'))
    markup.add(types.InlineKeyboardButton("⬅️ Back", callback_data=f'select:{mac}'))
    bot.edit_message_text(
        text,
        call.message.chat.id,
        call.message.message_id,
        reply_markup=markup,
        parse_mode="HTML"
    )

@bot.callback_query_handler(func=lambda call: call.data.startswith('schedule_delete:'))
def schedule_delete(call):
    prefix, rest = call.data.split(':', 1)
    mac, idx = rest.rsplit(':', 1)
    idx = int(idx)
    # Remove the schedule from nft_schedules
    if mac in nft_schedules and len(nft_schedules[mac]) > idx:
        rule = nft_schedules[mac][idx]
        if rule.get('type') == 'schedule':
            nft_schedules[mac].pop(idx)
            if not nft_schedules[mac]:
                nft_schedules.pop(mac)
            save_nft_schedules(nft_schedules)
            bot.answer_callback_query(call.id, "Schedule block deleted.")
    device_selected(type('obj', (object,), {'data': f'select:{mac}', 'message': call.message, 'id': call.id})())

# Handler to delete all user messages (including commands)
@bot.message_handler(func=lambda message: True)
def delete_user_message(message):
    try:
        bot.delete_message(message.chat.id, message.message_id)
    except Exception:
        pass

@bot.callback_query_handler(func=lambda call: call.data.startswith('refresh_device:'))
def refresh_device_menu(call):
    mac = call.data.split(':', 1)[1]
    device_selected(type('obj', (object,), {'data': f'select:{mac}', 'message': call.message, 'id': call.id})())

# Start polling
bot.polling()
