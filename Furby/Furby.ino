/*
Furby Mouth Control System with Real-Time Audio Lip Sync

Hardware:
- Adafruit Motor Shield v2: http://www.adafruit.com/products/1438
- Analog 2-axis Thumb Joystick: https://www.adafruit.com/product/512

Wiring:
- A0 -> Button (other side to GND)
- A1 -> Joystick Y axis
- A3 -> CAM HOME sensor (Furby PCB pin 23, LOW when at home)

Mouth Positions:
- 0° = mouth fully closed (HOME position)
- 45° = mouth fully open (half of 90° zone)
- Volume 0 → 0°, Volume 100 → 45°

Real-Time Lip Sync Protocol:
- "v:XXX" where XXX is volume (0-100)
- Mouth position is proportional to volume
*/

#include <Adafruit_MotorShield.h>

// Pin definitions
const int BUTTON_PIN = A0;           // Trigger mouth cycle
const int JOYSTICK_Y_PIN = A1;       // Manual control
const int CAM_HOME_PIN = A3;         // CAM HOME sensor (LOW = at home)

// Motor settings
const int MOTOR_SPEED = 180;         // Fixed speed for calibration/mouth cycle
const int MAX_SPEED = 225;           // Max joystick speed
const int MIN_SPEED = 50;            // Min speed to overcome inertia
const int DEADZONE = 100;            // Joystick deadzone
const int SLOW_SPEED = 10;           // Slow speed for precise homing

// Timing (will be calibrated on startup, these are defaults in ms)
unsigned long fullCycleTime = 2000;  // Time for 360° rotation
unsigned long mouthZoneTime = 600;   // Time for 90° (30% of cycle)

// Real-time proportional lip sync settings
unsigned long maxMouthTime = 250;     // Time for 45° (will be set to mouthZoneTime/2 after calibration)
unsigned long currentMouthPos = 0;    // Current mouth position in ms (0 = closed, maxMouthTime = fully open)
unsigned long targetMouthPos = 0;     // Target mouth position based on volume
unsigned long lastVolumeTime = 0;     // Last time we received volume data
const int VOLUME_TIMEOUT_MS = 300;    // Close mouth if no volume data for this long
const int MIN_MOVE_TIME = 10;         // Minimum movement time in ms
bool lipSyncActive = false;           // Only control mouth when lip sync is active

// State tracking
bool lastButtonState = HIGH;
bool lastCamHomeState = HIGH;
bool isCalibrated = false;
unsigned long currentPosition = 0;   // Estimated position in ms from HOME

// Create the motor shield object
Adafruit_MotorShield AFMS = Adafruit_MotorShield();
Adafruit_DCMotor *myMotor = AFMS.getMotor(1);

// ============ MOTOR CONTROL FUNCTIONS ============

void stopMotor() {
  myMotor->run(RELEASE);
  myMotor->setSpeed(0);
}

void runForward() {
  myMotor->setSpeed(MOTOR_SPEED);
  myMotor->run(FORWARD);
}

void runBackward() {
  myMotor->setSpeed(MOTOR_SPEED);
  myMotor->run(BACKWARD);
}

// Slowly reverse until HOME sensor is triggered (for precise positioning)
void slowReverseToHome() {
  if (digitalRead(CAM_HOME_PIN) == LOW) {
    // Already at HOME
    return;
  }
  
  Serial.println("Slowly reversing to HOME...");
  myMotor->setSpeed(SLOW_SPEED);
  myMotor->run(BACKWARD);
  
  while (digitalRead(CAM_HOME_PIN) == HIGH) {
    delay(5);
  }
  
  stopMotor();
  Serial.println("At true HOME position.");
}

// ============ CALIBRATION ============

void calibrate() {
  Serial.println("Calibrating... Finding CAM HOME...");
  
  // Step 1: Run forward until we find CAM HOME
  runForward();
  while (digitalRead(CAM_HOME_PIN) == HIGH) {
    delay(10);
  }
  stopMotor();
  Serial.println("Found HOME position!");
  delay(200);
  
  // Step 2: Measure full cycle time
  Serial.println("Measuring full cycle time...");
  runForward();
  
  // Wait until we leave HOME
  while (digitalRead(CAM_HOME_PIN) == LOW) {
    delay(10);
  }
  
  // Start timing
  unsigned long startTime = millis();
  
  // Wait until we return to HOME
  while (digitalRead(CAM_HOME_PIN) == HIGH) {
    delay(10);
  }
  
  stopMotor();
  fullCycleTime = millis() - startTime;
  mouthZoneTime = fullCycleTime / 4;  // 25% of cycle = 90°
  maxMouthTime = mouthZoneTime / 2;   // 45° = half of 90° zone (max mouth open)
  
  Serial.print("Full cycle time: ");
  Serial.print(fullCycleTime);
  Serial.println(" ms");
  
  Serial.print("Mouth zone time (90°): ");
  Serial.print(mouthZoneTime);
  Serial.println(" ms");
  
  Serial.print("Max mouth open time (45°): ");
  Serial.print(maxMouthTime);
  Serial.println(" ms");
  
  // Step 3: Slowly reverse to true HOME position (compensate for inertia overshoot)
  slowReverseToHome();
  
  isCalibrated = true;
  currentPosition = 0;
  currentMouthPos = 0;
  targetMouthPos = 0;
  
  Serial.println("Calibration complete!");
  Serial.println("Press button for one mouth cycle.");
  Serial.println("Serial commands: m=mouth, h=home, c=calibrate, v:XX=volume, r=reset, ?=help");
}

// ============ MOUTH CONTROL ============

// Execute one mouth open/close cycle (0° → 90° → 0°)
// Stays within the first quarter, returns to HOME after each cycle
void mouthCycle() {
  if (!isCalibrated) {
    Serial.println("Not calibrated!");
    return;
  }
  
  Serial.println("Mouth cycle start");
  
  // Forward: 0° → 90° (mouth opens and closes)
  runForward();
  delay(mouthZoneTime);
  stopMotor();
  
  delay(50);  // Brief pause
  
  // Backward: 90° → 0° (return to HOME)
  runBackward();
  delay(mouthZoneTime);
  stopMotor();
  
  currentPosition = 0;  // Back at HOME
  Serial.println("Mouth cycle done");
}

// Move to HOME position
void goHome() {
  Serial.println("Going to HOME...");
  runForward();
  while (digitalRead(CAM_HOME_PIN) == HIGH) {
    delay(10);
  }
  stopMotor();
  currentPosition = 0;
  Serial.println("At HOME");
}

// ============ REAL-TIME PROPORTIONAL LIP SYNC ============

// Check if mouth is at HOME position (fully closed)
bool isAtHome() {
  return digitalRead(CAM_HOME_PIN) == LOW;
}

// Move mouth toward target position (call this frequently in loop)
void updateMouthPosition() {
  if (!isCalibrated) return;
  
  // Check for volume timeout - deactivate lip sync if no data received
  if (lipSyncActive && (millis() - lastVolumeTime > VOLUME_TIMEOUT_MS)) {
    // Return to home before deactivating
    if (!isAtHome()) {
      runBackward();
      delay(20);
      stopMotor();
      // Check if we reached home
      if (isAtHome()) {
        currentMouthPos = 0;
        targetMouthPos = 0;
        lipSyncActive = false;
        stopMotor();
        Serial.println("Lip sync timeout - returned to HOME");
      }
    } else {
      // Already at home, just deactivate
      currentMouthPos = 0;
      targetMouthPos = 0;
      lipSyncActive = false;
      stopMotor();
    }
    return;
  }
  
  // If lip sync is not active, do nothing
  if (!lipSyncActive) {
    return;
  }
  
  // Case 1: Need to close mouth (target is 0)
  if (targetMouthPos == 0) {
    if (isAtHome()) {
      // Already at home, stop and reset position
      stopMotor();
      currentMouthPos = 0;
      return;
    } else {
      // Not at home, move backward until we hit HOME sensor
      runBackward();
      delay(20);
      stopMotor();
      
      // Check if we reached home
      if (isAtHome()) {
        currentMouthPos = 0;
      }
      return;
    }
  }
  
  // Case 2: Need to open mouth (target > 0)
  // If at HOME, we know we're at position 0
  if (isAtHome()) {
    currentMouthPos = 0;
  }
  
  // Calculate difference between current and target
  long diff = (long)targetMouthPos - (long)currentMouthPos;
  
  if (abs(diff) < MIN_MOVE_TIME) {
    // Close enough, stop motor
    stopMotor();
    return;
  }
  
  // Move toward target
  if (diff > 0) {
    // Need to open more (move forward)
    unsigned long moveTime = min((unsigned long)diff, (unsigned long)20);
    runForward();
    delay(moveTime);
    stopMotor();
    currentMouthPos += moveTime;
  } else {
    // Need to close a bit (move backward)
    unsigned long moveTime = min((unsigned long)(-diff), (unsigned long)20);
    runBackward();
    delay(moveTime);
    stopMotor();
    currentMouthPos -= moveTime;
  }
  
  // Clamp position
  currentMouthPos = constrain(currentMouthPos, 0, maxMouthTime);
}

// Set target mouth position based on volume (0-100)
void setVolumeTarget(int volume) {
  if (!isCalibrated) return;
  
  lastVolumeTime = millis();
  lipSyncActive = true;  // Activate lip sync mode when receiving volume data
  
  // Map volume (0-100) to mouth position (0 to maxMouthTime)
  // volume 0 = closed (0), volume 100 = fully open (maxMouthTime)
  targetMouthPos = map(volume, 0, 100, 0, maxMouthTime);
}

// Read volume command from Serial (format: "v:XX" where XX is 0-100)
void readVolumeFromSerial() {
  char numBuffer[8];
  int idx = 0;
  
  // Read digits
  while (Serial.available() && idx < 7) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') break;
    if (isdigit(c)) {
      numBuffer[idx++] = c;
    }
  }
  numBuffer[idx] = '\0';
  
  if (idx > 0) {
    int volume = atoi(numBuffer);
    volume = constrain(volume, 0, 100);
    setVolumeTarget(volume);
  }
}

// Reset lip sync state (close mouth by returning to HOME sensor)
void resetLipSync() {
  lipSyncActive = false;
  targetMouthPos = 0;
  
  // Move backward until HOME sensor is triggered
  if (!isAtHome()) {
    runBackward();
    unsigned long startTime = millis();
    // Timeout after 2 seconds to prevent getting stuck
    while (!isAtHome() && (millis() - startTime < 2000)) {
      delay(10);
    }
    stopMotor();
  }
  
  currentMouthPos = 0;
  Serial.println("Lip sync reset - at HOME");
}

// ============ SETUP ============

void setup() {
  Serial.begin(9600);
  Serial.println("Furby Mouth Control - Starting...");

  pinMode(BUTTON_PIN, INPUT_PULLUP);
  pinMode(CAM_HOME_PIN, INPUT_PULLUP);

  if (!AFMS.begin()) {
    Serial.println("Could not find Motor Shield. Check wiring.");
    while (1);
  }
  Serial.println("Motor Shield found.");

  stopMotor();
  
  // Skip auto-calibrate - test sensor first
  calibrate();
  
  Serial.println("Ready. Use 't' to test CAM HOME sensor, 'c' to calibrate.");
}

// ============ MAIN LOOP ============

void loop() {
  // Process serial commands
  processSerialCommand();
  
  // Update mouth position for real-time lip sync
  updateMouthPosition();

  // Button press -> trigger one mouth cycle
  bool buttonState = digitalRead(BUTTON_PIN);
  if (buttonState == LOW && lastButtonState == HIGH) {
    mouthCycle();
  }
  lastButtonState = buttonState;

  // Joystick control with variable speed
  int joystickY = analogRead(JOYSTICK_Y_PIN);
  int deviation = joystickY - 512;
  
  if (abs(deviation) > DEADZONE) {
    // Joystick is active - disable lip sync mode and take manual control
    lipSyncActive = false;
    targetMouthPos = 0;
    currentMouthPos = 0;  // Reset position tracking (joystick will control directly)
    
    // Calculate speed based on joystick position
    int speed = map(abs(deviation), DEADZONE, 512, MIN_SPEED, MAX_SPEED);
    speed = constrain(speed, MIN_SPEED, MAX_SPEED);
    
    myMotor->setSpeed(speed);
    
    if (deviation > 0) {
      myMotor->run(FORWARD);
    } else {
      myMotor->run(BACKWARD);
    }
    
    // Track when we pass HOME
    bool camHome = digitalRead(CAM_HOME_PIN);
    if (camHome == LOW && lastCamHomeState == HIGH) {
      Serial.println(">> Passed HOME <<");
      currentPosition = 0;
    }
    lastCamHomeState = camHome;
  } else if (!lipSyncActive) {
    // Only stop motor if not in lip sync mode
    stopMotor();
  }

  delay(5);  // Faster loop for smoother lip sync
}

// ============ SERIAL COMMAND INTERFACE ============

void processSerialCommand() {
  while (Serial.available()) {
    char cmd = Serial.read();
    
    switch (cmd) {
      case 'm':  // Mouth cycle
        mouthCycle();
        break;
        
      case 'h':  // Go to HOME
        goHome();
        break;
        
      case 'c':  // Re-calibrate
        calibrate();
        break;
        
      case 'f':  // Forward burst (100ms)
        runForward();
        delay(100);
        stopMotor();
        Serial.println("Forward 100ms");
        break;
        
      case 'b':  // Backward burst (100ms)
        runBackward();
        delay(100);
        stopMotor();
        Serial.println("Backward 100ms");
        break;
        
      case 's':  // Stop
        stopMotor();
        Serial.println("Stopped");
        break;
        
      case 'v':  // Volume input for lip sync (format: v:XX where XX is 0-100)
        // Skip the colon if present
        if (Serial.available() && Serial.peek() == ':') {
          Serial.read();  // consume ':'
        }
        readVolumeFromSerial();
        break;
        
      case 'r':  // Reset lip sync
        resetLipSync();
        break;
        
      case 't':  // Test CAM HOME sensor
        Serial.print("CAM HOME sensor (A3): ");
        if (digitalRead(CAM_HOME_PIN) == LOW) {
          Serial.println("LOW (at HOME)");
        } else {
          Serial.println("HIGH (not at HOME)");
        }
        break;
        
      case '?':  // Help
        Serial.println("Commands:");
        Serial.println("  t = test CAM HOME sensor");
        Serial.println("  m = mouth cycle");
        Serial.println("  h = go home");
        Serial.println("  c = calibrate");
        Serial.println("  v:XX = volume level (0-100) for lip sync");
        Serial.println("  r = reset lip sync");
        Serial.println("  f = forward 100ms");
        Serial.println("  b = backward 100ms");
        Serial.println("  s = stop");
        break;
        
      default:
        // Ignore unknown characters (like newlines)
        break;
    }
  }
}