const IOT_SWITCH_COLORS = { on: "#16a34a", off: "#94a3b8", unknown: "#f59e0b" };

function iotSwitchState(device) {
  if (!device) return "unknown";
  const val = device.state ?? device.power;
  if (val === true || val === 1 || val === "on" || val === "true") return "on";
  if (val === false || val === 0 || val === "off" || val === "false") return "off";
  return "unknown";
}

function iotSwitchColor(device) {
  return IOT_SWITCH_COLORS[iotSwitchState(device)] || IOT_SWITCH_COLORS.unknown;
}

function iotSwitchClass(device) {
  const st = iotSwitchState(device);
  return `iot-switch-${st}`;
}

window.IotSwitchColors = { IOT_SWITCH_COLORS, iotSwitchState, iotSwitchColor, iotSwitchClass };
