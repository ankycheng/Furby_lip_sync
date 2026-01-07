#!/usr/bin/env python3
"""
Furby Audio-Driven Lip Sync Controller

This script:
1. Converts text to speech using Google TTS
2. Analyzes audio amplitude in real-time
3. Sends volume levels to Arduino via Serial
4. Plays the audio simultaneously

Usage:
    python furby_speak.py --port /dev/tty.usbmodem* --text "Hello, I am Furby!"
    python furby_speak.py --port /dev/tty.usbmodem* --file script.txt

Requirements:
    pip install gtts pydub pyserial numpy
    brew install ffmpeg  (or apt-get install ffmpeg on Linux)
"""

import argparse
import io
import os
import sys
import time
import threading
import tempfile
import numpy as np

try:
    import serial
except ImportError:
    print("Error: pyserial not installed. Run: pip install pyserial")
    sys.exit(1)

try:
    from gtts import gTTS
except ImportError:
    print("Error: gtts not installed. Run: pip install gtts")
    sys.exit(1)

try:
    from pydub import AudioSegment
except ImportError:
    print("Error: pydub not installed. Run: pip install pydub")
    sys.exit(1)

try:
    import sounddevice as sd
except ImportError:
    print("Error: sounddevice not installed. Run: pip install sounddevice")
    sys.exit(1)


class FurbySpeaker:
    def __init__(self, port: str, baud_rate: int = 9600, audio_delay_ms: int = 300,
                 return_home_duration_ms: int = 500, amplitude: float = 1.0):
        """Initialize the Furby speaker controller.
        
        Args:
            port: Serial port for Arduino
            baud_rate: Serial baud rate
            audio_delay_ms: Delay (ms) to compensate for audio playback latency.
                           Positive = mouth moves later (audio plays first)
                           Negative = mouth moves earlier (mouth opens first)
            return_home_duration_ms: Time (ms) to smoothly return mouth to home position
            amplitude: Multiplier for mouth movement (1.0 = normal, 2.0 = double, etc.)
        """
        self.port = port
        self.baud_rate = baud_rate
        self.serial_conn = None
        self.chunk_duration_ms = 50  # Analyze audio in 50ms chunks
        self.volume_threshold = 30   # Match Arduino's VOLUME_THRESHOLD
        self.audio_delay_ms = audio_delay_ms  # Compensate for audio playback latency
        self.return_home_duration_ms = return_home_duration_ms  # Smooth return to home
        self.amplitude = amplitude  # Mouth movement multiplier
        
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
            self.send_command("r")  # Reset lip sync before disconnecting
            time.sleep(0.1)
            self.serial_conn.close()
            print("Disconnected from Arduino")
    
    def send_command(self, cmd: str):
        """Send a command to Arduino."""
        if self.serial_conn and self.serial_conn.is_open:
            self.serial_conn.write(f"{cmd}\n".encode())
    
    def send_volume(self, volume: int):
        """Send volume level (0-100) to Arduino."""
        volume = max(0, min(100, volume))
        self.send_command(f"v:{volume}")
    
    def text_to_speech(self, text: str, lang: str = "en") -> AudioSegment:
        """Convert text to speech using Google TTS."""
        print(f"Converting text to speech: '{text[:50]}{'...' if len(text) > 50 else ''}'")
        
        # Create TTS
        tts = gTTS(text=text, lang=lang)
        
        # Save to temp file and load as AudioSegment
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as fp:
            temp_path = fp.name
            tts.save(temp_path)
        
        audio = AudioSegment.from_mp3(temp_path)
        os.unlink(temp_path)  # Clean up temp file
        
        print(f"Audio duration: {len(audio) / 1000:.2f} seconds")
        return audio
    
    def analyze_audio_chunks(self, audio: AudioSegment) -> list:
        """Analyze audio and return volume levels for each chunk."""
        volumes = []
        duration_ms = len(audio)
        
        for start_ms in range(0, duration_ms, self.chunk_duration_ms):
            end_ms = min(start_ms + self.chunk_duration_ms, duration_ms)
            chunk = audio[start_ms:end_ms]
            
            # Get RMS (root mean square) as volume indicator
            samples = np.array(chunk.get_array_of_samples())
            if len(samples) > 0:
                rms = np.sqrt(np.mean(samples.astype(float) ** 2))
                # Normalize to 0-100 scale
                # Typical RMS for speech is 1000-10000, adjust as needed
                volume = int(rms / 100)
                # Apply amplitude multiplier for larger movements
                volume = int(volume * self.amplitude)
                # Clamp to 0-100
                volume = max(0, min(100, volume))
            else:
                volume = 0
            
            volumes.append(volume)
        
        # Show volume statistics
        if volumes:
            avg_vol = sum(volumes) / len(volumes)
            max_vol = max(volumes)
            print(f"Volume stats: avg={avg_vol:.1f}, max={max_vol}, amplitude={self.amplitude}x")
        
        return volumes
    
    def smooth_return_to_home(self, last_volume: int):
        """Smoothly return the mouth to home position (closed).
        
        Args:
            last_volume: The last volume level sent, used as starting point
        """
        if last_volume <= 0:
            return
            
        # Calculate number of steps for smooth transition
        step_duration_ms = 50  # Send updates every 50ms
        num_steps = max(1, self.return_home_duration_ms // step_duration_ms)
        
        print(f"Returning to home ({self.return_home_duration_ms}ms)...")
        
        for i in range(num_steps):
            # Linear interpolation from last_volume to 0
            progress = (i + 1) / num_steps
            volume = int(last_volume * (1 - progress))
            self.send_volume(volume)
            time.sleep(step_duration_ms / 1000.0)
        
        # Ensure we end at 0
        self.send_volume(0)
    
    def play_with_lipsync(self, audio: AudioSegment, volumes: list):
        """Play audio while sending volume data to Arduino."""
        
        # Convert audio to numpy array for sounddevice playback
        samples = np.array(audio.get_array_of_samples(), dtype=np.float32)
        # Normalize to -1.0 to 1.0 range
        samples = samples / (2 ** (audio.sample_width * 8 - 1))
        
        # Handle stereo audio
        if audio.channels == 2:
            samples = samples.reshape((-1, 2))
        
        sample_rate = audio.frame_rate
        audio_duration_ms = len(audio)
        audio_duration_sec = audio_duration_ms / 1000.0
        
        print(f"Playing audio with lip sync (duration: {audio_duration_ms}ms, chunks: {len(volumes)}, motor delay: {self.audio_delay_ms}ms)...")
        
        # Track playback state
        playback_finished = threading.Event()
        last_nonzero_volume = 0
        
        def play_audio():
            sd.play(samples, sample_rate)
            sd.wait()
            playback_finished.set()
        
        # Start audio playback FIRST
        audio_thread = threading.Thread(target=play_audio)
        audio_thread.start()
        
        # Record the exact moment audio started
        audio_start_time = time.time()
        
        # Wait for motor delay (let audio play first before moving mouth)
        # Positive delay = motor waits (audio leads)
        # Negative delay = motor starts early (motor leads)
        if self.audio_delay_ms > 0:
            time.sleep(self.audio_delay_ms / 1000.0)
        
        # Now send motor commands synchronized with audio position
        motor_start_time = time.time()
        
        for i, volume in enumerate(volumes):
            # Check if playback already finished
            if playback_finished.is_set():
                break
            
            # Calculate when this chunk corresponds to in the audio
            # (accounting for the delay we already applied)
            audio_position_ms = i * self.chunk_duration_ms
            
            # Calculate target time relative to motor start
            target_time = motor_start_time + (audio_position_ms / 1000.0)
            
            # Wait until it's time to send
            current_time = time.time()
            wait_time = target_time - current_time
            if wait_time > 0:
                time.sleep(wait_time)
            
            self.send_volume(volume)
            if volume > 0:
                last_nonzero_volume = volume
        
        # Wait for audio to finish
        audio_thread.join()
        
        # Calculate actual timing for debugging
        total_time = time.time() - audio_start_time
        print(f"Audio finished (total time: {total_time*1000:.0f}ms, expected: {audio_duration_ms}ms)")
        
        # Smoothly return mouth to home position
        time.sleep(0.05)
        self.smooth_return_to_home(last_nonzero_volume)
        
        print("Playback complete")
    
    def speak(self, text: str, lang: str = "en"):
        """Convert text to speech and play with lip sync."""
        # Convert text to audio
        audio = self.text_to_speech(text, lang)
        
        # Analyze audio for volume levels
        print("Analyzing audio amplitude...")
        volumes = self.analyze_audio_chunks(audio)
        
        # Play with lip sync
        self.play_with_lipsync(audio, volumes)
    
    def speak_from_file(self, filepath: str, lang: str = "en"):
        """Read text from file and speak it."""
        with open(filepath, 'r', encoding='utf-8') as f:
            text = f.read().strip()
        
        if text:
            self.speak(text, lang)
        else:
            print(f"Error: File '{filepath}' is empty")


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
        description="Furby Audio-Driven Lip Sync Controller",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python furby_speak.py --list-ports
  python furby_speak.py --port /dev/tty.usbmodem14101 --text "Hello world"
  python furby_speak.py --port /dev/tty.usbmodem14101 --file script.txt
  python furby_speak.py --port /dev/tty.usbmodem14101 --text "Test" --audio-delay 100
  python furby_speak.py --port /dev/tty.usbmodem14101 --text "Test" --return-home 800
  python furby_speak.py --port /dev/tty.usbmodem14101 --text "Test" --amplitude 2.5
        """
    )
    
    parser.add_argument("--port", "-p", help="Serial port for Arduino")
    parser.add_argument("--text", "-t", help="Text to speak")
    parser.add_argument("--file", "-f", help="File containing text to speak")
    parser.add_argument("--lang", "-l", default="en", 
                        help="Language code (default: en, use zh-TW for Traditional Chinese)")
    parser.add_argument("--audio-delay", "-d", type=int, default=0,
                        help="Motor delay in ms (default: 0). "
                             "Positive = motor waits, audio plays first. "
                             "Negative = motor moves first. "
                             "Adjust based on your system's audio latency.")
    parser.add_argument("--return-home", "-r", type=int, default=500,
                        help="Duration (ms) to smoothly return mouth to home position after speech (default: 500)")
    parser.add_argument("--amplitude", "-a", type=float, default=1.5,
                        help="Mouth movement amplitude multiplier (default: 1.5). "
                             "Higher = larger movements. Try 2.0-3.0 for more dramatic motion.")
    parser.add_argument("--list-ports", action="store_true", help="List available serial ports")
    
    args = parser.parse_args()
    
    if args.list_ports:
        list_serial_ports()
        return
    
    if not args.port:
        print("Error: --port is required")
        list_serial_ports()
        return
    
    if not args.text and not args.file:
        print("Error: Either --text or --file is required")
        return
    
    # Create speaker and connect
    speaker = FurbySpeaker(args.port, audio_delay_ms=args.audio_delay,
                          return_home_duration_ms=args.return_home,
                          amplitude=args.amplitude)
    
    if not speaker.connect():
        return
    
    try:
        if args.file:
            speaker.speak_from_file(args.file, args.lang)
        else:
            speaker.speak(args.text, args.lang)
    except KeyboardInterrupt:
        print("\nInterrupted")
    finally:
        speaker.disconnect()


if __name__ == "__main__":
    main()

