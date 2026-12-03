import cv2
import numpy as np
import time
import autopy
import pyautogui
import HandTrackingModule as htm

W_CAM, H_CAM = 640, 480
SMOOTHING = 3
MOVE_THRESH = 2

cap = cv2.VideoCapture(0)
cap.set(3, W_CAM)
cap.set(4, H_CAM)

detector = htm.handDetector(maxHands=1)
wScr, hScr = autopy.screen.size()

calib = {"top_left": None, "bottom_right": None}


def map_range(val, src, dst):
    return np.interp(np.clip(val, *src), src, dst)


def calibrate():
    print("Calibration : coin SUPERIEUR GAUCHE → 'c'")
    while True:
        ok, img = cap.read()
        img = detector.findHands(img)
        lm, _ = detector.findPosition(img)
        cv2.putText(img, "Coin supérieur gauche : 'c'", (20, 40),
                    cv2.FONT_HERSHEY_PLAIN, 2, (0, 255, 0), 2)
        cv2.imshow("Calibration", img)
        if cv2.waitKey(1) & 0xFF == ord('c') and lm:
            calib["top_left"] = lm[9][1], lm[9][2]
            break

    print("Calibration : coin INFÉRIEUR DROIT → 'c'")
    while True:
        ok, img = cap.read()
        img = detector.findHands(img)
        lm, _ = detector.findPosition(img)
        cv2.putText(img, "Coin inférieur droit : 'c'", (20, 40),
                    cv2.FONT_HERSHEY_PLAIN, 2, (0, 255, 0), 2)
        cv2.imshow("Calibration", img)
        if cv2.waitKey(1) & 0xFF == ord('c') and lm:
            calib["bottom_right"] = lm[9][1], lm[9][2]
            break

    cv2.destroyWindow("Calibration")
    print("✔ Calibration terminée.")


calibrate()

plocX = plocY = 0
fist_active = False
last_scroll_time = time.time()
scroll_cooldown = 0.01  # scroll toutes les 10 ms

while True:
    ok, img = cap.read()
    img = detector.findHands(img)
    lm, _ = detector.findPosition(img)

    if lm and calib["top_left"] and calib["bottom_right"]:
        # --- mapping main -> écran ---
        x_hand, y_hand = lm[9][1:]
        x_screen = map_range(x_hand,
                             (calib["top_left"][0],  calib["bottom_right"][0]),
                             (0, wScr))
        y_screen = map_range(y_hand,
                             (calib["top_left"][1],  calib["bottom_right"][1]),
                             (0, hScr))

        clocX = plocX + (x_screen - plocX) / SMOOTHING
        clocY = plocY + (y_screen - plocY) / SMOOTHING

        fingers = detector.fingersUp()

        # --- Déplacement souris (main ouverte) ---
        if fingers == [0, 1, 1, 1, 1]:
            if abs(clocX - plocX) + abs(clocY - plocY) > MOVE_THRESH:
                autopy.mouse.move(clocX, clocY)
                plocX, plocY = clocX, clocY
            cv2.circle(img, (x_hand, y_hand), 8, (255, 0, 255), cv2.FILLED)
            fist_active = False

        # --- CLIC GAUCHE (poing fermé) ---
        elif fingers == [0, 0, 0, 0, 0]:
            if not fist_active:
                pyautogui.click()
                fist_active = True
        else:
            fist_active = False

        # --- SCROLL CONTINU (index + majeur levés) ---
    SCROLL_DEADZONE = 15  # baisse le deadzone pour plus de sensibilité en bas
    SCROLL_SENS = 4
    SCROLL_MAX = 25

    if fingers == [0, 1, 1, 0, 0] and len(lm) >= 13:
        index_y = lm[8][2]
        major_y = lm[12][2]
        dy = index_y - major_y
        now = time.time()
        print("dy:", dy)   # Pour voir la valeur
        if abs(dy) > SCROLL_DEADZONE and now - last_scroll_time > scroll_cooldown:
            scroll_amount = int(np.clip(abs(dy)//SCROLL_SENS, 1, SCROLL_MAX))
            direction = -1 if dy < 0 else 1
            pyautogui.scroll(direction * scroll_amount)
            last_scroll_time = now

    cv2.imshow("HorizonX", img)
    if cv2.waitKey(1) & 0xFF == ord('q'):
        break

cap.release()
cv2.destroyAllWindows()
