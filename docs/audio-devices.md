# Audio devices and Bluetooth

Prefer a USB microphone or wireless receiver exposing USB Audio. For DJI Mic Mini, connect the **receiver** to the Pi using its supported data cable/adapter, then inspect `lsusb`, `arecord -l` and `arecord -L`. Connecting or charging a transmitter alone is not evidence of a Linux audio input.

To pair a Bluetooth microphone interactively:

```sh
sudo rfkill unblock bluetooth
bluetoothctl
```

In bluetoothctl, use `power on`, `agent on`, `default-agent`, `scan on`; put the device in pairing mode, then use `scan off`, `pair ADDRESS`, `trust ADDRESS`, `connect ADDRESS`, and `quit`. Inspect `bluetoothctl info ADDRESS` and `wpctl status`. A paired/trusted device can still be disconnected. `br-connection-page-timeout` means the connection attempt timed out, so first check range, power and connections to other hosts.

A headset microphone needs HFP/HSP input support. A2DP playback alone does not supply a microphone. Use `wpctl status` and `pw-cli enum-params DEVICE_ID EnumProfile` to inspect profiles on the installed PipeWire version; profile indices vary. After selecting an available headset profile with `wpctl set-profile DEVICE_ID PROFILE_INDEX`, choose the microphone source using `wpctl set-default SOURCE_ID`.

CPAL on Linux uses ALSA. A PipeWire Bluetooth source must therefore be exposed through the installed ALSA PipeWire/default plugin, not passed as a PipeWire numeric node ID to `audio.device`. Check `arecord -L` for a `pipewire` or suitable `default` PCM. A source appearing only in `wpctl` is not yet proof that the collector can open it. Run a short collector session and verify level/samples before relying on it. Do not replace an existing `~/.asoundrc` without reviewing its purpose. This station does not reconfigure the user's audio graph automatically.

DJI documents that direct computer Bluetooth recording needs actual compatibility testing and has lower quality than its receiver path. Bluetooth is limited to a maximum 16 kHz/16-bit for the devices described; a 44.1/48 kHz application stream may reflect system resampling and does not restore that bandwidth. Bluetooth buffering also adds latency. Record the selected path and measure cross-stream alignment.

Sources: [BlueZ bluetoothctl](https://github.com/bluez/bluez/blob/master/doc/bluetoothctl.rst), [WirePlumber profiles](https://pipewire.pages.freedesktop.org/wireplumber/design/understanding_session_management.html), [DJI Bluetooth compatibility](https://support.dji.com/help/content?customId=en-us03400009954&documentType=artical&lang=en&paperDocType=paper&re=CA&spaceId=34), [DJI computer receiver setup](https://support.dji.com/help/content?customId=en-us03400011680&lang=en&re=GB&spaceId=34).
