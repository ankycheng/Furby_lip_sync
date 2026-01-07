#!/usr/bin/env python3
"""
Furby Real-Time Audio Lip Sync Controller

This script:
1. Captures audio from microphone in real-time
2. Calculates volume level
3. Sends volume to Arduino for proportional mouth control

Usage:
    python furby_realtime.py --port /dev/cu.usbmodem11301
    python furby_realtime.py --port /dev/cu.usbmodem11301 --sensitivity 2.0

Requirements:
    pip install pyserial sounddevice numpy
"""

import argparse
import sys
import time
import threading
import numpy as np

try:
    import serial
except ImportError:
    print("Error: pyserial not installed. Run: pip install pyserial")
    sys.exit(1)

try:
    import sounddevice as sd
except ImportError:
    print("Error: sounddevice not installed. Run: pip install sounddevice")
    sys.exit(1)


class RealtimeLipSync:
    def __init__(self, port: str, baud_rate: int = 9600, sensitivity: float = 1.0):
        """Initialize real-time lip sync controller.
        
        Args:
            port: Serial port for Arduino
            baud_rate: Serial baud rate
            sensitivity: Volume sensitivity multiplier (higher = more sensitive)
        """
        self.port = port
        self.baud_rate = baud_rate
        self.sensitivity = sensitivity
        self.serial_conn = None
        self.running = False
        self.current_volume = 0
        self.lock = threading.Lock()
        
        # Audio settings
        self.sample_rate = 44100
        self.block_size = 1024  # ~23ms at 44100Hz
        
        # Noise gate - volumes below this threshold are treated as 0
        self.noise_gate = 40  # Adjust this value to filter out background noise
        
    def connect(self) -> bool:
        """Connect to Arduino via Serial."""
        try:
            self.serial_conn = serial.Serial(self.port, self.baud_rate, timeout=1)
            time.sleep(2)  # Wait for Arduino to reset
            print(f"Connected to Arduino on {self.port}")
            
            # Clear any pending data
            self.serial_conn.reset_input_buffer()
            return True
        except serial.SerialException as e:
            print(f"Error connecting to {self.port}: {e}")
            return False
    
    def disconnect(self):
        """Disconnect from Arduino."""
        if self.serial_conn and self.serial_conn.is_open:
            # self.send_command("r")  # Reset lip sync - temporarily disabled
            # time.sleep(0.1)
            self.serial_conn.close()
            print("Disconnected from Arduino")
    
    def send_command(self, cmd: str):
        """Send a command to Arduino."""
        if self.serial_conn and self.serial_conn.is_open:
            try:
                self.serial_conn.write(f"{cmd}\n".encode())
            except serial.SerialException:
                pass
    
    def send_volume(self, volume: int):
        """Send volume level (0-100) to Arduino."""
        volume = max(0, min(100, volume))
        self.send_command(f"v:{volume}")
    
    def audio_callback(self, indata, frames, time_info, status):
        """Callback for audio input stream."""
        if status:
            print(f"Audio status: {status}")
        
        # Calculate RMS (root mean square) as volume indicator
        rms = np.sqrt(np.mean(indata ** 2))
        
        # Convert to 0-100 scale with sensitivity adjustment
        # Typical speech RMS is 0.01-0.1, adjust multiplier as needed
        volume = int(rms * 1500 * self.sensitivity)
        volume = min(100, volume)
        
        # Apply noise gate - treat low volumes as silence
        if volume < self.noise_gate:
            volume = 0
        
        with self.lock:
            self.current_volume = volume
    
    def volume_sender_thread(self):
        """Thread that sends volume data to Arduino."""
        last_volume = -1
        
        while self.running:
            with self.lock:
                volume = self.current_volume
            
            # Only send if volume changed significantly
            if abs(volume - last_volume) >= 2 or (volume == 0 and last_volume != 0):
                self.send_volume(volume)
                last_volume = volume
            
            time.sleep(0.03)  # ~33 updates per second
    
    def run(self):
        """Start real-time lip sync."""
        self.running = True
        
        # Start volume sender thread
        sender_thread = threading.Thread(target=self.volume_sender_thread, daemon=True)
        sender_thread.start()
        
        print(f"\n🎤 Real-time lip sync active (sensitivity: {self.sensitivity})")
        print("Speak into the microphone - Furby's mouth will follow!")
        print("Press Ctrl+C to stop.\n")
        
        try:
            # Start audio input stream
            with sd.InputStream(
                samplerate=self.sample_rate,
                blocksize=self.block_size,
                channels=1,
                callback=self.audio_callback
            ):
                # Display volume meter
                while self.running:
                    with self.lock:
                        vol = self.current_volume
                    
                    # Simple volume meter
                    bar_length = vol // 2
                    bar = "█" * bar_length + "░" * (50 - bar_length)
                    print(f"\rVolume: [{bar}] {vol:3d}%", end="", flush=True)
                    
                    time.sleep(0.05)
                    
        except KeyboardInterrupt:
            print("\n\nStopping...")
        finally:
            self.running = False
            time.sleep(0.1)  # Let sender thread finish
    
    def stop(self):
        """Stop the lip sync."""
        self.running = False


def list_audio_devices():
    """List available audio input devices."""
    print("Available audio input devices:")
    devices = sd.query_devices()
    for i, device in enumerate(devices):
        if device['max_input_channels'] > 0:
            default_marker = " (default)" if i == sd.default.device[0] else ""
            print(f"  [{i}] {device['name']}{default_marker}")


def list_serial_ports():
    """List available serial ports."""
    import serial.tools.list_ports
    ports = serial.tools.list_ports.comports()
    if ports:
        print("Available serial ports:")
        for port in ports:
            print(f"  {port.device} - {port.description}")
    else:
        print("No serial ports found")


def main():
    parser = argparse.ArgumentParser(
        description="Furby Real-Time Audio Lip Sync Controller",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python furby_realtime.py --list-ports
  python furby_realtime.py --list-audio
  python furby_realtime.py --port /dev/cu.usbmodem11301
  python furby_realtime.py --port /dev/cu.usbmodem11301 --sensitivity 2.0
        """
    )
    
    parser.add_argument("--port", "-p", help="Serial port for Arduino")
    parser.add_argument("--sensitivity", "-s", type=float, default=3.0,
                        help="Volume sensitivity multiplier (default: 3.0, higher = more sensitive)")
    parser.add_argument("--list-ports", action="store_true", help="List available serial ports")
    parser.add_argument("--list-audio", action="store_true", help="List available audio input devices")
    
    args = parser.parse_args()
    
    if args.list_ports:
        list_serial_ports()
        return
    
    if args.list_audio:
        list_audio_devices()
        return
    
    if not args.port:
        print("Error: --port is required")
        list_serial_ports()
        return
    
    # Create controller and connect
    controller = RealtimeLipSync(args.port, sensitivity=args.sensitivity)
    
    if not controller.connect():
        return
    
    try:
        controller.run()
    except Exception as e:
        print(f"Error: {e}")
    finally:
        controller.disconnect()


if __name__ == "__main__":
    main()

