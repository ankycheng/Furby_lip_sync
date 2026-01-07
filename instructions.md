## How to Use furby_realtime.py (Real-Time Lip Sync)

### Installation (Mac)

Open the Terminal app, navigate to the project folder using `cd /path/to/Furby_lip_sync`, then create a virtual environment by running `python3 -m venv venv`. Activate it with `source venv/bin/activate`, then install the required packages by running `pip install -r requirements.txt`.

### Usage

This program makes Furby's mouth move in real-time based on your voice. Connect your Arduino to your Mac via USB cable, then run `python furby_realtime.py --port /dev/cu.usbmodem11301` in the Terminal (replace `/dev/cu.usbmodem11301` with your actual port name — you can find it by running `python furby_realtime.py --list-ports`). Once started, speak into your microphone and Furby's mouth will open and close according to your voice volume. Press Ctrl+C to stop the program.
