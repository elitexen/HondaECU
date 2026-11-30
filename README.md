[![Build](https://github.com/elitexen/HondaECU/actions/workflows/build.yml/badge.svg)](https://github.com/elitexen/HondaECU/actions/workflows/build.yml)

# HondaECU

A diagnostic and flashing tool for Honda ECUs over the K-line. It runs on Windows and Linux.

* Read and write ECU flash (`.bin` dumps and `.htf` tune files, with checksum fixing)
* Read, write and format the ECU EEPROM
* Live data logging
* Read and clear diagnostic trouble codes

### Please Donate!

Research and development takes time and money. Since it is my goal to keep this project opensource, if you find this project useful, please consider donating. (Original author: Ryan Hope)

[![paypal](https://www.paypalobjects.com/en_US/i/btn/btn_donateCC_LG.gif)](https://www.paypal.com/cgi-bin/webscr?cmd=_s-xclick&hosted_button_id=XL3H864LE567E)

## Installing

Download the latest `HondaECU` build for your platform from the
[releases](https://github.com/elitexen/HondaECU/releases) page, or from the artifacts of the latest
[build](https://github.com/elitexen/HondaECU/actions/workflows/build.yml).

HondaECU talks to the adapter's FTDI chip directly through libusb, so the adapter needs a one-time setup:

### Windows

The adapter needs the **WinUSB** driver instead of the FTDI serial (VCP) driver:

1. Download and run [Zadig](https://zadig.akeo.ie/).
2. Choose *Options > List All Devices* and select your FTDI / K-line adapter.
3. Select **WinUSB** (libusbK also works) and click *Replace Driver*.
4. Unplug and replug the adapter.

No other DLLs or drivers are needed; libusb is bundled.

### Linux

Allow your user to access FTDI adapters with a udev rule, then unplug and replug the adapter:

```
sudo cp packaging/linux/70-hondaecu-ftdi.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules && sudo udevadm trigger
```

The kernel's `ftdi_sio` serial driver is detached automatically while HondaECU uses the adapter.
If the adapter shows up as *no access*, the rule isn't active yet. *Help > USB Setup* in the app
explains the fix for your platform.

## Running from source

Requires Python 3.10 or newer.

```
python -m venv .venv
.venv/bin/pip install -e .          # Windows: .venv\Scripts\pip install -e .
.venv/bin/hondaecu                   # Windows: .venv\Scripts\hondaecu
```

On Linux you also need the system libusb (`libusb1` on Fedora, `libusb-1.0-0` on Debian/Ubuntu);
it is usually installed already.

### Simulator

`hondaecu --simulate` runs the full application against a simulated ECU, with no hardware needed.
Use *Simulator > ECU powered* (Ctrl+P) to switch the simulated ECU off and on, for example to walk
through Security Access. The password is the default `HelloHowAreYou`.

### Development

```
pip install -e ".[dev]"
pytest                                          # protocol, worker and GUI tests (uses the simulator)
cd packaging && pyinstaller hondaecu.spec       # build a single-file executable in packaging/dist
```

GitHub Actions builds and tests on Windows and Linux for every push. Pushing a `v*` tag publishes
a release.

## Checksums

| Model        | Year      | ROM Size | Keihin Code    | Checksum<br>Address | Start<br>Offset | CPU    | Pinout<br>(Gnd,+12,Kline) |
|--------------|-----------|----------|----------------|------------------|--------|--------|----------------|
| Z125M        | 2019      | 92 kb    | 38770-K0F-A01  | 0                | 8000   | M16C   | 10,1,30        |
| CRF110F      | 2019      | 64 kb    | 38770-KYK-D12  | 0                | 8000   | M16C   | 10,1,30        |
| MSX125       | 2017      | 64 kb    | 38770-K26-B13  | 0                | 8000   | M16C   | 10,1,30        |
| MSX125       | 2014      | 48 kb    | 38770-K26-911  | 0                | 4000   | M16C   | 10,1,30        |
| CBR250R      | 2012      | 56 kb    | 38770-KYJ-971  | DFEF             |        |        |                |
| CBR250R HRC  | 2014      | 256 kb   | 38770-K33-R51  | 18FFE            |        |        |                |
| CBR250RR HRC | 2017      | 1024 kb  | 38770-K64-R02  | 7FFF8            |        |        |                |
| CRF250R      | 2011      | 256 kb   | 38770-KRN-E52  | 1FFFA            |        |        |                |
| CRF250R      | 2013      | 256 kb   | 38770-KRN-E73  | 18FFE            |        |        |                |
| CRF250R      | 2014      | 256 kb   | 38770-KRN-E82  | 19FFE            |        |        |                |
| CRF250R      | 2015      | 256 kb   | 38770-KRN-E92  | 19FFE            |        |        |                |
| NSF250R      | 2013      | 256 kb   | 38770-NX7-033  | 18FFE            |        |        |                |
| VTR250       | 2015      | 256 kb   | 38770-KFK-632  | 3FFF8            |        |        |                |
| CBR300R HRC  | 2014      | 256 kb   | 38770-K33-R01  | 18FFE            |        |        |                |
| CB300        | 2008-2012 | 56 kb    | 38770-KVK-xxx  | DFEF             |        |        |                |
| SH300        | 2009      | 56 kb    | 38770-KTW-901  | DFEF             |        |        |                |
| XRE 300      | 2009-2012 | 56 kb    | 38770-KWT-xxx  | DFEF             |        |        |                |
| CRF450R      | 2009      | 256 kb   | 38770-MEN-E21  | 1FFFA            |        |        |                |
| CRF450R      | 2011      | 256 kb   | 38770-MEN-E52  | 1FFFA            |        |        |                |
| CRF450R      | 2014      | 256 kb   | 38770-MEN-A73  | 19FFE            |        |        |                |
| CB500R       | 2014      | 256 kb   | 38770-MGZ-B01  | 3FFF8            |        | PPC    | 12,23,25       |
| CBR600RR     | 2007-2016 | 256 kb   | 38770-Mxx-xxx  | 3FFF8            |        | M32R   |                |
| CB600F       | 2010      | 256 kb   | 38770-MGM-B11  | 3FFF8            |        |        |                |
| CB650F       | 2015      | 256 kb   | 38770-MJE-B41  | 3FFF8            |        |        |                |
| CB600F/R     | 2010-2011 | 256 kb   | 38770-MFG-Bxx- | 3FFF8            |        |        |                |
| Transalp700  | 2013      | 256 kb   | 38770-MFF-B01  | 3FFF8            |        |        |                |
| Shadow 750   | 2009      | 256 kb   | 38770-MGE-B21  | 3FFF8            |        |        |                |
| NC750X       | 2015      | 256 kb   | 38770-Mxx-xxx  | 3FFF8            |        |        |                |
| NC750S       | 2016      | 512 kb   | 38770-MJL-D72  | 7FFF8            |        |        |                |
| VFR800F      | 2015      | 512 kb   | 38770-MJM-J13  | 7FFF8            |        |        |                |
| CB1000R      | 2008-2016 | 256 kb   | 38770-Mxx-xxx  | 3FFF8            |        |        |                |
| CBR1000RR    | 2004-2005 | 256 kb   | 38770-MEL-xxx  | 3FFFC            |        | M32R   |                |
| CBR1000RR    | 2006-2016 | 256 kb   | 38770-Mxx-xxx  | 3FFF8            |        | M32R   |                |
| CBR1000RR    | 2017      | 1024 kb  | 38770-MKFA-D72 | FFFF8            |        |        |                |
| VFR1200F     | 2010      | 1024 kb  | 38770-MGE-D02  | 7FFF8            |        |        |                |
| GL1800       | 2015      | 256 kb   | 38770-MJK-J21  | 3FFF8            |        |        |                |

## Hardware

The easiest way to talk to the ECU via the k-line is a USB to serial (TTL) converter, and a serial to k-line converter. This code assumes you are using a FTDI based USB to serial converter. For the serial to k-line converter, I recommend the schematic below that uses optocouplers to keep the bike power isolated from your electronics.

![kline_interface](http://projects.gonzos.net/wp-content/uploads/2017/04/CTX-kline-interface-1024x514.png)

### Bench Harness

If you make a bench harness to work with your ECU you will need a 2.5 amp power supply. The ECU will power-up with a 2.0 amp power supply but transfer rates will be slow and you will get CRC errors.

## Tuning Software

* http://www.tunerpro.net
* http://www.romraider.com
* https://www.evc.de/en/product/ols/software


## General Resources

* http://forum.pgmfi.org/index.php
* http://ecuhacking.activeboard.com
* http://www.motorsport-brix.de
* https://gonzos.net/projects/ctx-obd
* http://opengarages.org/handbook/ebook

## MCU Resources

* https://www.renesas.com/us/en/doc/products/mpumcu/doc/m16c/r01ds0031ej0210_m16c65.pdf
