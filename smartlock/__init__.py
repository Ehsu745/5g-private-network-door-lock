"""smartlock：人臉偵測（YuNet）與辨識（SFace）、相機、設定。

改寫自我參與的智慧門鎖專題 smart-door-lock（https://github.com/Ehsu745/smart-door-lock），只保留 doorlink 用到的模組：
  config    設定（Config dataclass，從環境變數讀取）
  face      人臉偵測與辨識、capture、train
  camera    相機（rpicam-vid / Picamera2 / USB）
  security  讀 .env 設定檔
"""
__version__ = '2.9.0'
