# CLAUDE.md

Firmware for a Daisy Seed (STM32H750) on the **DXC Mother** multichannel board. It runs a live-patchable
node graph (`direk::Engine`, from `core/` of this repository) that a PC editor edits over USB-CDC, with UART MIDI in and out
and the patch saved to QSPI flash.

## Build / flash

From this directory (Git Bash or the VS Code tasks in `.vscode/tasks.json`):

```sh
make clean; make              # -> build/main.elf / main.bin
make program-boot             # once per Seed: flash the Daisy bootloader (DFU mode: hold BOOT, press RESET; VS Code task `program-boot`)
make flash                    # flash the app over USB: bootloader.py puts the running app into the bootloader, dfu-util -w waits and flashes (VS Code task `flash`); if that fails, press RESET
make program-dfu              # flash the app over USB (press RESET, then flash while the bootloader LED pulses)
DEBUG=1 make                  # debug build
```

- The app runs from SRAM via the **Daisy bootloader** (`APP_TYPE = BOOT_SRAM` in `firmware.mk`). With the DaisySP nodes
  the code is ≈ 161 KB, more than the 128 KB internal flash. The bootloader keeps the app in QSPI from `0x90040000` and
  copies it to SRAM at boot. `make program-boot` installs the **2000 ms** bootloader (`BOOT_BIN` in `firmware.mk`): it waits ≈ 2 s for DFU first, so RESET always gets you in, even when the app is stuck (e.g. an overloaded patch starves the main loop). The 10 ms variant boots faster but leaves `make flash` as the only way in. `make program` (ST-Link to internal flash) and the VS Code tasks
  `program` / `build_and_program` no longer work: libDaisy refuses them for a bootloader app.
- QSPI layout (8 MB): `0..256 KB` patches (`FlashStore`), app from `0x90040000` (at most 480 KB), the rest is free. Leave the last 4 KB alone: reading
  its last 64 bytes hangs the chip. `DaisyFlash::erase/write` hold a `direk::DaisyQspiPause`: no access to the memory-mapped window during a write.
- Firmware update from the web editor: `direk::Updater` (`core/Update.h`) receives the new image in SDRAM, checks it and writes it to
  `0x90040000` while the audio keeps running, then resets. Raise the version in `kFirmware` (`main.cpp`) for every release; keep the board name.
- USB audio: `direk::DaisyUsb::setAudio` (called from `DaisyApp::start` with the audio stopped) turns the port into an 8-channel UAC1 sound card when the patch
  asks for it. A new layout re-enumerates the device with another serial number, so the COM number changes too. Needs `USBD_MAX_NUM_INTERFACES >= 4` in libDaisy.
- Linker script: `targets/daisy/platform/STM32H750IB_sram_bss.lds` (`LDSCRIPT` in `firmware.mk`). It is stock libDaisy's
  `STM32H750IB_sram.lds` with `.bss` in SRAM instead of DTCM, because the static data (≈ 229 KB) does not fit in the 128 KB DTCM.
- DaisySP nodes: `USE_DAISYSP = 1` in `firmware.mk` (`EngineDaisySP.cpp`, `-DDIREK_DAISYSP`). `make USE_DAISYSP=0` builds without them
  (the editor then refuses those nodes), but the app type stays `BOOT_SRAM`.
- libDaisy and DaisySP must be built first: `make libs` (or the task `build_all`). It builds libDaisy with `-O2`; its own `-O3` costs 14 KB more SRAM.
- Typical size: SRAM ≈ 93% of 480 KB (code + `.bss`), DTCM ≈ 70% (prepared program; the rest is stack), SDRAM ≈ 60 MB (Engine's big pool).
- Known warnings: `daisy_dxc_mother.h` uses `inline` variables (C++17) while the build uses `-std=gnu++14`. They're harmless.
- There are no unit tests here. Engine's own tests are in `test/`.

## Dependencies

Paths are relative to the root of this repository. libDaisy and DaisySP are the pinned submodules in `third_party/` (another copy: `make LIBDAISY_DIR=...`):
`git submodule update --init third_party/libDaisy-dxc third_party/DaisySP`, and then in `third_party/libDaisy-dxc`:
`git submodule update --init --depth 1 Drivers/STM32H7xx_HAL_Driver Drivers/CMSIS-Device/ST/STM32H7xx Drivers/CMSIS_5 Drivers/CMSIS-DSP Middlewares/ST/STM32_USB_Device_Library`.

| What | Where | Notes |
|---|---|---|
| libDaisy (**modified**) | `third_party/libDaisy-dxc` | The fork `JaysonDirkz/libDaisy`, branch `TDM_multichannel_audio`, based on libDaisy v9: SAI2 TDM support in `src/per/sai.*`, both SAIs combined in one audio callback (`src/hid/audio.cpp`), and the board headers. Stock libDaisy (`third_party/libDaisy`) **won't compile** this firmware. Rebuild after updating |
| Board support `DaisyDxcMother` | `src/daisy_dxc_mother.h` in that fork | Seed init, I2C codec register tables, SAI2 8-ch TDM config |
| UART MIDI | `targets/daisy/platform/DaisyMidiUart.h` | `direk::DaisyMidiUart`, a `direk::MidiPort` for `direk::Host` on libDaisy's `UartHandler`: DMA circular RX into a ring, TX ring pushed without waiting into the UART's 16-byte FIFO, and its own restart of the DMA reception after a receive error |
| DaisySP | `third_party/DaisySP` | Must be on **master**, not the tag `v1.0.0`: `EngineDaisySP.cpp` needs `LadderFilter` and `PitchShifter::Process(const float&)`. Rebuild after updating |
| Node definitions | `shared/nodes.json` | Single source of truth; see the `CLAUDE.md` in the root |

## Hardware / audio layout

- `DaisyDxcMother::Init()` sets up SAI2 at 48 kHz, 32 bit, **8-ch TDM** (A = RX from 2× ADAU1979 ADC, B = TX to the AK4438 DAC;
  pins D24–D28). The codecs are configured over I2C (D11/D12). `StartAudio()` calls `codec.Init_2()` **after** audio starts,
  because the ADAU1979 PLL needs the clocks to lock.
- **The codec boards have their own supply (the synth), so the Seed may have power while they don't.** Driving their clock pins then feeds
  them through the protection diodes (measured: 2.16 V on the DAC's 3V3) and the AK4438 hangs when the synth comes on, until the synth has
  been off again. So libDaisy's `DaisyDxcMother` keeps the SAI2 pins released and SAI2 off until the I2C lines are high (their pull-ups are
  on the codec boards), and releases them again when a codec stops answering. `hw.PollCodecs()` in the main loop does that; it returns true
  when it restarted the audio, and then `daisyIrqPriorities()` must run again. Until then `in[2..9]` is silent. Never start SAI2 with its pins
  released: it can't finish a frame, so it can't be stopped either. Tested 2026-12-27: 0 V with the synth off, sound when the synth comes
  on after the Daisy, and again after switching the synth off and on.
- Audio callback channels: `in/out[0..1]` = onboard Seed codec (SAI1), `in/out[2..9]` = DXC Mother codecs (SAI2).
  That gives 10 in and 10 out, which matches Engine's `io.adc`/`io.dac` = 10 in `nodes.json`. If you change the channel count,
  change both.
- Sample rate (16, 32, 48, 96 kHz) and block size (8..128) are picked in the editor (Device menu, Direk command AUDIO) and saved with the
  patch; default 48 kHz, 48. `DaisyApp::start(rate, block)` switches: `hw.ChangeAudio()` (libDaisy fork) stops the audio and
  sets the codecs and clocks. MCLK is 512 fs, 256 fs at 96 kHz. **192 kHz is impossible on this board**: the AK4438 then takes 4 channels
  per data line and all 8 are on one line. The Seed's own codec (AK4556) detects the rate; a Seed 1.1 (WM8731) would need its rate
  register set above 48 kHz. Measured with the sequencer (one block, whole interrupt): 48/48 18%, 48/8 38%, 96/48 36%, 96/8 77%.
- The CPU runs at 480 MHz: `hw.Init(true)` (`DaisyDxcMother::Init(bool boost)`
  in the libDaisy fork; the other projects keep the default 400 MHz).
- MIDI: UART5, TX = D6, RX = D5. On a successful init it sends SysEx `F0 'DXCinit' F7`.
- GPIO: `direk::DaisyGpio` (`targets/daisy/platform/DaisyGpio.h`) gives patches `digital.in/out` and `analog.in/out` on the pins the board leaves
  free: D0–D4, D7–D10, D13–D23, D29, D30 (analog in A0–A8, analog out on D22/D23). `reserved` in `board.json` (run `tools/gen_board.py` after a change) lists the rest: D5/D6 MIDI,
  D11/D12 I2C, D24–D28 SAI2. Use a pin in new firmware code? Add it there.
- The LED blinks at 1 Hz as a heartbeat (`DaisyApp`).

## Runtime architecture (`main.cpp`)

`main.cpp` only holds what belongs to this hardware: the codecs (`changeAudio()`, `startAudio()` and `PollCodecs()` in `loop()`), the MIDI pins and the
firmware version. The rest is shared by all Daisy boards, in `targets/daisy/platform/DaisyApp.h`: start-up order, audio callback, USB, patch storage,
updates, main loop and LED. That in turn uses `core/Host.h` (no libDaisy, so Direk also works on other MCUs) and the separate headers in
`targets/daisy/platform/`. `DESIGN.md` says which code belongs where. The Makefile is `targets/daisy/platform/firmware.mk` plus the libDaisy fork.

**Audio interrupt:** `DaisyApp::audio` only calls `host.audio(in, out, size)`. That does, in order:
1. MIDI in: the bytes the UART received (`DaisyMidiUart`'s ring, filled by libDaisy's DMA callback) to
   `graph.midiIn(raw, n)`, so a message counts in the same block. Engine's parser handles running status, realtime bytes and sysex.
2. The block: `graph.process()`, timed into `graph.stats.max_load_us` (the editor shows this as cpu%).
   The time includes the rest of the audio interrupt (libDaisy's sample conversion for 10 in/10 out and MIDI, ≈ 20 us per block):
   `direk::DaisyAudioTime` (`targets/daisy/platform/DaisyAudioTime.h`) times the whole interrupt and reports it to the Host. A block that computes longer than it
   lasts counts as an overrun (`graph.stats.overruns`, cleared after each STATS). What happens then is picked in the editor (list
   "overload: ..." in the Device menu, Direk command OVERLOAD; saved with the patch): 0 = keep processing (ragged; default),
   1 = skip the next block with silence. Mode 0 skips a block after 4 late ones in a row.
   In every mode the main loop is entitled to 2% of the time: when it falls a whole block short (load above ≈ 98%), one block is skipped. Every skip lasts until the main loop has done one full
   round, so the editor keeps working and removing a box recovers everything. Tested on the Daisy up to 40 ladders (~300%).
3. MIDI out: `graph.midiOut()` / `graph.sysexOut()` to the port's TX ring, only while it has room (otherwise the message waits in
   the graph), then `flush()` puts it in the UART's 16-byte TX FIFO without waiting.

MIDI runs every block, also in a skipped block and while the main loop is stuck. Only the audio callback reads and writes the
port's rings (the `DXCinit` sysex goes in before audio starts). Measured: no lost or extra messages at all
sequencer tempos, MIDI in up to 1000 messages/s, learn works.

**Interrupt priorities:** `daisyIrqPriorities()` puts the audio DMA (DMA1 streams 0/1/3/4) at 1 and USB (OTG_FS) at 0, so `UsbRx` (and
`daisyUsbCommands` in it) still runs when the audio interrupt eats all the time. It must run **before** `StartAudio`: audio starts before USB,
and with equal priority the audio interrupt disturbed USB enumeration. About 1 in 3 boots then failed (Windows code 10, often a port
without serial number, e.g. COM10). Measured with `boottest.py`: 20/20 resets and 5/5 flashes OK after the fix.

**Profiler:** `DaisyProfiler` sets up TIM5 at 19997 Hz (not a multiple of the 1 kHz block rate, priority 0, above the audio DMA) and
`graph.setProfiler()`. When the editor's "CPU per Box" checkbox (View menu) is on, the timer runs and each tick calls `graph.profileSample()`.
The period must be given to `TimerHandle::Init`: with auto-reload preload, a later `SetPeriod` only applies after the first overflow (~18 s).
Measured with `patch.direk`: about +2% cpu while on, 0 while off.

**Main loop:** `host.loop(now)`: the bytes `UsbRx` (interrupt) put in the Host's 4 KB ring go to `graph.feed()`, then `graph.poll(now)`
sends values, dumps, saves and stats to the editor (batched by `host.setWriter`, up to 1 KB per USB transfer). When the ring is nearly full,
`direk::daisyUsbHold` (`targets/daisy/platform/DaisyUsbFlow.h`) NAKs the USB endpoint so the PC waits; it lets go after 250 blocks without a main loop round, so
`make flash` still works with a stuck main loop. Then the LED heartbeat.

**Persistence:** `direk::FlashStore<4096> store(qspi, 0, sector)` (its 4 KB buffer is in SDRAM): two slots of 60 KB at QSPI offset 0 and 60 KB, each a header (sequence number,
length, CRC32) and the image from `graph.serialize()`. `store.begin(graph)` (before audio starts) hooks up SAVE and loads the newest valid
slot into `graph.blobBuffer()` (SDRAM; no RAM copy). SAVE writes the other slot with the header last, so a power cut during a SAVE leaves
the previous patch; an image equal to the loaded one writes nothing; only 4 KB sectors that differ are erased and written. It runs in
steps from `poll()` (one sector erase or write per call), so the editor keeps getting its meters in between; the code runs from SRAM, so
audio and MIDI keep going. The image (Direk protocol 25) holds only the program, the cells the editor manages (constants, knob/slider/
numbox values, triggers; state such as phases and counters starts at 0 after a reboot) and the used part of the meta, so a few KB.
The bootloader leaves the first 256 KB of QSPI untouched (the app starts at `0x90040000`), so they don't clash.
When the image format changes (as with protocol 25), the Daisy rejects the old patch once at boot and starts empty.

**Memory:** Engine has one memory pool in two parts that the editor lays out: a fast part (56 KB, internal RAM, starts with the cells)
and a big part (buffers and large DaisySP objects). `-DDIREK_POOL_SDRAM` (Makefile `C_DEFS`) puts the big part in SDRAM (all of it minus a
4 MB reserve for `DSY_SDRAM_BSS`, ≈ 60 MB). Without it, the build will not fit in internal RAM.

## Important gotchas

- `direk::DaisyMidiUart` has one static DMA buffer (`DMA_BUFFER_MEM_SECTION`, D2 SRAM: DMA buffers must not be in DTCM), so use only one
  instance. Don't also init `MidiSimple` on the same UART.

## Local files

- `main.cpp`: app (see above).
- `targets/daisy/platform/bootloader.py`: used by `make flash`. Sends `0x00 "DXC-BOOTLOADER" 0x00` to the Daisy's USB port (VID/PID 0483:5740). `daisyUsbCommands()` in `DaisyFirmware.h`
  recognises it (an invalid COBS frame, so the editor never sends it) and calls `System::ResetToBootloader(DAISY_INFINITE_TIMEOUT)`.
  This is deliberately outside Direk. It fails if the editor has the port open. Its `send()` is shared with `boottest.py`.
- `boottest.py reset N` / `boottest.py flash N`: restarts the Daisy N times (`0x00 "DXC-RESET" 0x00` = like the RESET button, or
  `make flash`) and checks that the port opens and answers PING each time. Stops at the first failure (then press RESET).
- `bench/`: benchmark firmware for the Engine interpreter. `python bench/run.py` (editor closed) builds and flashes it, prints cycles
  per instruction per sample for test patches (`gen_patches.py`: 100× `+`, 100× `phasor`, 24× `ladder`, `patch.direk`) and for a block-execution
  prototype, then flashes the normal firmware back (`--keep` leaves the benchmark on). `--ops`: a chain of 16 per audio node type
  instead (block and island), to measure the execution core per type. `--krate`: modulation (lfo -> map -> ladder/VCA) at audio
  rate against an emulated control rate with smoothing. `--seq`: `bench/seq_metro.direk` (fixed copy of the sequencer of 2026-12-19) as is against an emulated block-rate
  metro and against the metro forced to block-rate (`forced`). `pong.json` is the Daisy's PONG for the compiler;
  delete it to fetch a fresh one (normal firmware must be running). Results are in Direk `METINGEN.md`.
- `bench/patch.direk`: a patch saved by the editor, used by the benchmark only.

## Conventions

- Code comments and the Direk docs are in **Dutch**. Follow that when editing existing comments.
- Keep `main.cpp` to hardware hookups. Anything Direk-generic belongs in Direk (`core/Host.h`), without libDaisy.
