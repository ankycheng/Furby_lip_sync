#!/usr/bin/env python3
"""
Furby Text-to-Speech with Real-Time Lip Sync

Converts text to speech, plays the audio, and controls Furby's mouth
based on real-time audio amplitude analysis.

Usage:
    python furby_tts.py --port /dev/tty.usbmodem* --text "Hello!"
    python furby_tts.py --list-ports

Requirements:
    pip install gtts pydub pyserial numpy sounddevice
    brew install ffmpeg  (macOS) or apt-get install ffmpeg (Linux)
"""

import argparse
import os
import sys
import time
import threading
import tempfile
from dataclasses import dataclass

import numpy as np

# Import required libraries with error handling
try:
    import serial
    import serial.tools.list_ports
except ImportError:
    sys.exit("Error: pyserial not installed. Run: pip install pyserial")

try:
    from gtts import gTTS
except ImportError:
    sys.exit("Error: gtts not installed. Run: pip install gtts")

try:
    from pydub import AudioSegment
except ImportError:
    sys.exit("Error: pydub not installed. Run: pip install pydub")

try:
    import sounddevice as sd
except ImportError:
    sys.exit("Error: sounddevice not installed. Run: pip install sounddevice")


@dataclass
class LipSyncConfig:
    """Configuration for lip sync behavior."""
    chunk_duration_ms: int = 50      # Analyze audio in chunks of this size
    audio_delay_ms: int = 200        # Delay motor commands to sync with audio latency
    audio_startup_latency_ms: int = 150  # Fixed compensation for audio system startup latency
    return_home_ms: int = 500        # Time to smoothly close mouth after speech
    amplitude: float = 1.5           # Multiplier for mouth movement intensity


class FurbyTTS:
    """Text-to-Speech controller for Furby with real-time lip sync."""
    
    def __init__(self, port: str, baud_rate: int = 9600, config: LipSyncConfig = None):
        """
        Initialize the Furby TTS controller.
        
        Args:
            port: Serial port connected to Arduino (e.g., /dev/tty.usbmodem14101)
            baud_rate: Serial communication speed (default: 9600)
            config: Lip sync configuration parameters
        """
        self.port = port
        self.baud_rate = baud_rate
        self.config = config or LipSyncConfig()
        self.serial_conn = None
    
    def connect(self) -> bool:
        """Establish serial connection with Arduino."""
        try:
            self.serial_conn = serial.Serial(self.port, self.baud_rate, timeout=1)
            time.sleep(2)  # Wait for Arduino to reset after serial connection
            self.serial_conn.reset_input_buffer()
            print(f"✓ Connected to Arduino on {self.port}")
            return True
        except serial.SerialException as e:
            print(f"✗ Connection failed: {e}")
            return False
    
    def disconnect(self):
        """Close serial connection and reset Furby to home position."""
        if self.serial_conn and self.serial_conn.is_open:
            self._send_command("r")  # Reset lip sync
            time.sleep(0.1)
            self.serial_conn.close()
            print("✓ Disconnected from Arduino")
    
    def _send_command(self, cmd: str):
        """Send a command string to Arduino via serial."""
        if self.serial_conn and self.serial_conn.is_open:
            self.serial_conn.write(f"{cmd}\n".encode())
    
    def _send_volume(self, volume: int):
        """
        Send volume level to Arduino for mouth control.
        
        Args:
            volume: Value 0-100 where 0=closed, 100=fully open
        """
        volume = max(0, min(100, volume))
        self._send_command(f"v:{volume}")
    
    def text_to_audio(self, text: str, lang: str = "en") -> AudioSegment:
        """
        Convert text to audio using Google Text-to-Speech.
        
        Args:
            text: Text to convert to speech
            lang: Language code (e.g., 'en', 'zh-TW', 'ja')
        
        Returns:
            AudioSegment containing the speech audio
        """
        preview = text[:50] + "..." if len(text) > 50 else text
        print(f"Converting to speech: '{preview}'")
        
        tts = gTTS(text=text, lang=lang)
        
        # Save to temp file and load as AudioSegment
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as fp:
            temp_path = fp.name
            tts.save(temp_path)
        
        audio = AudioSegment.from_mp3(temp_path)
        os.unlink(temp_path)
        
        duration_sec = len(audio) / 1000.0
        print(f"Audio duration: {duration_sec:.2f}s")
        return audio
    
    def analyze_volume_levels(self, audio: AudioSegment) -> list[int]:
        """
        Analyze audio and extract volume levels for each time chunk.
        
        Args:
            audio: AudioSegment to analyze
        
        Returns:
            List of volume levels (0-100) for each chunk
        """
        volumes = []
        duration_ms = len(audio)
        chunk_ms = self.config.chunk_duration_ms
        
        for start_ms in range(0, duration_ms, chunk_ms):
            end_ms = min(start_ms + chunk_ms, duration_ms)
            chunk = audio[start_ms:end_ms]
            
            # Calculate RMS (root mean square) as volume indicator
            samples = np.array(chunk.get_array_of_samples(), dtype=np.float64)
            
            if len(samples) > 0:
                rms = np.sqrt(np.mean(samples ** 2))
                # Convert RMS to 0-100 scale with amplitude multiplier
                volume = int((rms / 100) * self.config.amplitude)
                volume = max(0, min(100, volume))
            else:
                volume = 0
            
            volumes.append(volume)
        
        if volumes:
            avg_vol = sum(volumes) / len(volumes)
            max_vol = max(volumes)
            print(f"Volume analysis: avg={avg_vol:.1f}, max={max_vol}, chunks={len(volumes)}")
        
        return volumes
    
    def _smooth_close_mouth(self, last_volume: int):
        """
        Smoothly transition mouth from current position to closed.
        
        Args:
            last_volume: Starting volume level
        """
        if last_volume <= 0:
            return
        
        step_ms = 50
        num_steps = max(1, self.config.return_home_ms // step_ms)
        
        print(f"Closing mouth smoothly ({self.config.return_home_ms}ms)")
        
        for i in range(num_steps):
            progress = (i + 1) / num_steps
            volume = int(last_volume * (1 - progress))
            self._send_volume(volume)
            time.sleep(step_ms / 1000.0)
        
        self._send_volume(0)
    
    def play_with_lipsync(self, audio: AudioSegment, volumes: list[int]):
        """
        Play audio while synchronizing Furby's mouth movement with volume levels.
        
        Args:
            audio: AudioSegment to play
            volumes: Pre-analyzed volume levels for each chunk
        """
        # Convert audio to numpy array for sounddevice
        samples = np.array(audio.get_array_of_samples(), dtype=np.float32)
        samples = samples / (2 ** (audio.sample_width * 8 - 1))  # Normalize to [-1, 1]
        
        if audio.channels == 2:
            samples = samples.reshape((-1, 2))
        
        sample_rate = audio.frame_rate
        audio_duration_ms = len(audio)
        
        total_delay = self.config.audio_startup_latency_ms + self.config.audio_delay_ms
        print(f"Playing with lip sync (startup latency: {self.config.audio_startup_latency_ms}ms + "
              f"delay: {self.config.audio_delay_ms}ms = {total_delay}ms total)")
        
        playback_started = threading.Event()
        playback_finished = threading.Event()
        last_nonzero_volume = 0
        
        def play_audio_thread():
            # Signal that we're about to call sd.play()
            sd.play(samples, sample_rate)
            playback_started.set()  # Signal immediately after sd.play() is called
            sd.wait()
            playback_finished.set()
        
        # Start audio playback thread
        audio_thread = threading.Thread(target=play_audio_thread)
        audio_thread.start()
        
        # Wait until sd.play() has been called
        playback_started.wait()
        audio_start_time = time.time()
        
        # Apply total delay: startup latency + user-specified delay
        # This compensates for audio buffer filling and device latency
        if total_delay > 0:
            time.sleep(total_delay / 1000.0)
        
        motor_start_time = time.time()
        
        # Send volume commands synchronized with audio
        for i, volume in enumerate(volumes):
            if playback_finished.is_set():
                break
            
            # Calculate when this chunk should be sent
            audio_position_ms = i * self.config.chunk_duration_ms
            target_time = motor_start_time + (audio_position_ms / 1000.0)
            
            # Wait until it's time
            wait_time = target_time - time.time()
            if wait_time > 0:
                time.sleep(wait_time)
            
            self._send_volume(volume)
            if volume > 0:
                last_nonzero_volume = volume
        
        # Wait for audio to finish
        audio_thread.join()
        
        total_time_ms = (time.time() - audio_start_time) * 1000
        print(f"Audio complete (actual: {total_time_ms:.0f}ms, expected: {audio_duration_ms}ms)")
        
        # Smoothly close mouth
        time.sleep(0.05)
        self._smooth_close_mouth(last_nonzero_volume)
        print("✓ Playback complete")
    
    def speak(self, text: str, lang: str = "en"):
        """
        Main method: Convert text to speech and play with lip sync.
        
        Args:
            text: Text to speak
            lang: Language code for TTS
        """
        # Generate speech audio
        audio = self.text_to_audio(text, lang)
        
        # Analyze volume levels
        print("Analyzing audio amplitude...")
        volumes = self.analyze_volume_levels(audio)
        
        # Play with synchronized lip sync
        self.play_with_lipsync(audio, volumes)


def list_available_ports():
    """Print list of available serial ports."""
    ports = serial.tools.list_ports.comports()
    if ports:
        print("Available serial ports:")
        for port in ports:
            print(f"  {port.device} - {port.description}")
    else:
        print("No serial ports found")


def main():
    parser = argparse.ArgumentParser(
        description="Furby Text-to-Speech with Real-Time Lip Sync",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python furby_tts.py --list-ports
  python furby_tts.py -p /dev/tty.usbmodem14101 -t "Hello, I am Furby!"
  python furby_tts.py -p COM3 -t "Test" --amplitude 2.0 --delay 100
  
Timing adjustment:
  If mouth moves BEFORE audio: increase --startup-latency (try 200-400)
  If mouth moves AFTER audio: decrease --startup-latency or use negative --delay
        """
    )
    
    parser.add_argument("--port", "-p", help="Arduino serial port")
    parser.add_argument("--text", "-t", help="Text to speak")
    parser.add_argument("--lang", "-l", default="en",
                        help="Language code (default: en, zh-TW for Traditional Chinese)")
    parser.add_argument("--startup-latency", "-s", type=int, default=150,
                        help="Audio system startup latency compensation in ms (default: 150). "
                             "Increase if mouth moves before audio.")
    parser.add_argument("--delay", "-d", type=int, default=200,
                        help="Additional motor delay in ms (default: 200). Fine-tune after startup-latency.")
    parser.add_argument("--return-home", type=int, default=500,
                        help="Duration (ms) to smoothly close mouth after speech (default: 500)")
    parser.add_argument("--amplitude", "-a", type=float, default=1.5,
                        help="Mouth movement intensity multiplier (default: 1.5)")
    parser.add_argument("--list-ports", action="store_true", help="List available serial ports")
    
    args = parser.parse_args()
    
    if args.list_ports:
        list_available_ports()
        return
    
    if not args.port:
        print("Error: --port is required")
        list_available_ports()
        return
    
    if not args.text:
        print("Error: --text is required")
        return
    
    # Configure lip sync parameters
    config = LipSyncConfig(
        audio_delay_ms=args.delay,
        audio_startup_latency_ms=args.startup_latency,
        return_home_ms=args.return_home,
        amplitude=args.amplitude
    )
    
    # Create controller and connect
    furby = FurbyTTS(args.port, config=config)
    
    if not furby.connect():
        return
    
    try:
        furby.speak(args.text, args.lang)
    except KeyboardInterrupt:
        print("\nInterrupted by user")
    finally:
        furby.disconnect()


if __name__ == "__main__":
    main()

