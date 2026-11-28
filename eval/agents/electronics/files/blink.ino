// Blink an LED on pin 13 and read a potentiometer on A0
const int LED_PIN = 13;
const int POT_PIN = A0;

void setup() {
  pinMode(LED_PIN, OUTPUT);
  Serial.begin(9600);
}

void loop() {
  int value = analogRead(POT_PIN);
  Serial.println(value);
  digitalWrite(LED_PIN, HIGH);
  delay(value);
  digitalWrite(LED_PIN, LOW);
  delay(value);
}
