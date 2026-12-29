"""All nine fast-path routines as real steps or real handlers.

No fake success: a routine either produces operator steps that
verify on the surface, a local handler with a real answer
(time/date), or falls through (handled=False upstream) when it
cannot run here (e.g. lock/screenshot with no surface).
"""
from __future__ import annotations

import sys
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus

from friday.human.routines import RoutineStep

# Spoken app name -> (launch id ShellExecute can resolve, title text
# that proves the right window arrived, governing toggle). Launch
# ids are single tokens: a spoken multi-word name ("file explorer")
# is not a launch target and must never be handed to the shell.
APP_ALIASES: Dict[str, Tuple[str, str, str]] = {
    "calculator": ("calc", "Calculator", "system_control"),
    "calc": ("calc", "Calculator", "system_control"),
    "paint": ("mspaint", "Paint", "system_control"),
    "ms paint": ("mspaint", "Paint", "system_control"),
    "notepad": ("notepad", "Notepad", "files"),
    "file explorer": ("explorer", "Explorer", "files"),
    "explorer": ("explorer", "Explorer", "files"),
    "windows explorer": ("explorer", "Explorer", "files"),
    "file manager": ("explorer", "Explorer", "files"),
    "rustyfiles": ("rustyfiles", "RustyFiles", "files"),
    "rusty files": ("rustyfiles", "RustyFiles", "files"),
    "spotify": ("spotify", "Spotify", "system_control"),
    "chrome": ("chrome", "Chrome", "browser"),
    "google chrome": ("chrome", "Chrome", "browser"),
    "brave": ("brave", "Brave", "browser"),
    "brave browser": ("brave", "Brave", "browser"),
    "edge": ("msedge", "Edge", "browser"),
    "microsoft edge": ("msedge", "Edge", "browser"),
    "firefox": ("firefox", "Firefox", "browser"),
    "whatsapp": ("whatsapp", "WhatsApp", "messaging"),
    # Settings home, not the Display page (crazy76): bare
    # ms-settings: is allowlisted by the launch layer.
    "settings": ("ms-settings:", "Settings",
                 "system_control"),
    "windows settings": ("ms-settings:", "Settings",
                         "system_control"),
    "task manager": ("taskmgr", "Task Manager", "system_control"),
    "terminal": ("wt", "Terminal", "coding"),
    "windows terminal": ("wt", "Terminal", "coding"),
    "command prompt": ("cmd", "Command Prompt", "coding"),
    "cmd": ("cmd", "Command Prompt", "coding"),
    "powershell": ("powershell", "PowerShell", "coding"),
    "vs code": ("code", "Visual Studio Code", "coding"),
    "vscode": ("code", "Visual Studio Code", "coding"),
    "visual studio code": ("code", "Visual Studio Code", "coding"),
    "word": ("winword", "Word", "files"),
    "microsoft word": ("winword", "Word", "files"),
    "excel": ("excel", "Excel", "files"),
    "powerpoint": ("powerpnt", "PowerPoint", "files"),
    "snipping tool": ("snippingtool", "Snipping Tool",
                      "system_control"),
    "documents": ("Documents", "Documents", "files"),
    "downloads": ("Downloads", "Downloads", "files"),
    "desktop": ("Desktop", "Desktop", "files"),
    "pictures": ("Pictures", "Pictures", "files"),
    "music folder": ("Music", "Music", "files"),
    "videos": ("Videos", "Videos", "files"),
}

_SETTINGS_PAGES = {
    "display": "ms-settings:display", "sound": "ms-settings:sound",
    "wifi": "ms-settings:network-wifi",
    "wi-fi": "ms-settings:network-wifi",
    "bluetooth": "ms-settings:bluetooth",
    "apps": "ms-settings:appsfeatures",
    "privacy": "ms-settings:privacy",
    "update": "ms-settings:windowsupdate",
    "windows update": "ms-settings:windowsupdate",
    "network": "ms-settings:network",
    "notifications": "ms-settings:notifications",
    "notification": "ms-settings:notifications",
    "hotspot": "ms-settings:network-mobilehotspot",
    "camera": "ms-settings:privacy-webcam",
    "mic": "ms-settings:privacy-microphone",
    "microphone": "ms-settings:privacy-microphone",
    "location": "ms-settings:privacy-location",
    "default apps": "ms-settings:defaultapps",
    "startup": "ms-settings:startupapps",
    "power": "ms-settings:powersleep",
    "accessibility": "ms-settings:easeofaccess",
    "language": "ms-settings:regionlanguage",
    "time": "ms-settings:dateandtime",
    "date": "ms-settings:dateandtime",
    # Round3 pages (crazy136): bare nouns opened fake apps
    # (themes/backup/recovery/clipboard) and taskbar
    # near-miss-corrected to Task Manager.
    "accounts": "ms-settings:emailandaccounts",
    "storage": "ms-settings:storagesense",
    "battery": "ms-settings:batterysaver",
    "mouse": "ms-settings:mousetouchpad",
    "keyboard": "ms-settings:typing",
    "printer": "ms-settings:printers",
    "printers": "ms-settings:printers",
    "fonts": "ms-settings:fonts",
    "font": "ms-settings:fonts",
    "region": "ms-settings:regionlanguage",
    "personalization": "ms-settings:personalization",
    "gaming": "ms-settings:gaming-gamebar",
    "about": "ms-settings:about",
    "clipboard": "ms-settings:clipboard",
    "installed apps": "ms-settings:appsfeatures",
    "sign-in options": "ms-settings:signinoptions",
    "sign in options": "ms-settings:signinoptions",
    "lock screen": "ms-settings:personalization-lock",
    "themes": "ms-settings:themes",
    "theme": "ms-settings:themes",
    "taskbar": "ms-settings:taskbar",
    "start": "ms-settings:personalization-start",
    "search": "ms-settings:search",
    "backup": "ms-settings:backup",
    "recovery": "ms-settings:recovery",
    "activation": "ms-settings:activation",
    "troubleshoot": "ms-settings:troubleshoot",
    # Round4 exact pages (crazy163).
    "touchpad": "ms-settings:devices-touchpad",
    "pen": "ms-settings:pen",
    "focus": "ms-settings:quiethours",
    "focus assist": "ms-settings:quiethours",
    "do not disturb": "ms-settings:notifications",
    "date and time": "ms-settings:dateandtime",
    "date time": "ms-settings:dateandtime",
    "speech": "ms-settings:speech",
    "xbox game bar": "ms-settings:gaming-gamebar",
    "game bar": "ms-settings:gaming-gamebar",
    "remote desktop": "ms-settings:remotedesktop",
    "proxy": "ms-settings:network-proxy",
    "vpn": "ms-settings:network-vpn",
    "ethernet": "ms-settings:network-ethernet",
    "dial-up": "ms-settings:network-dialup",
    "dial up": "ms-settings:network-dialup",
    "ease of access": "ms-settings:easeofaccess",
    "magnifier": "ms-settings:easeofaccess-magnifier",
    "color filters": "ms-settings:easeofaccess-colorfilter",
    "color filter": "ms-settings:easeofaccess-colorfilter",
    "high contrast": "ms-settings:easeofaccess-highcontrast",
    "contrast themes": "ms-settings:easeofaccess-highcontrast",
    "narrator": "ms-settings:easeofaccess-narrator",
    "startup apps": "ms-settings:startupapps",
    "optional features": "ms-settings:optionalfeatures",
    "offline maps": "ms-settings:maps",
    "family": "ms-settings:family-group",
    "your info": "ms-settings:yourinfo",
    "sign-in": "ms-settings:signinoptions",
    "sign in": "ms-settings:signinoptions",
    "work access": "ms-settings:workplace",
    "other users": "ms-settings:otherusers",
    "sync": "ms-settings:sync",
    "multitasking": "ms-settings:multitasking",
    "projecting": "ms-settings:project",
    "project to this pc": "ms-settings:project",
    "shared experiences": "ms-settings:crossdevice",
    "phone": "ms-settings:mobile-devices",
    "mobile devices": "ms-settings:mobile-devices",
    "tablet": "ms-settings:tabletmode",
    "night light": "ms-settings:nightlight",
    "nightlight": "ms-settings:nightlight",
    "airplane mode": "ms-settings:network-airplanemode",
    "airplane": "ms-settings:network-airplanemode",
    "colors": "ms-settings:personalization-colors",
    "color": "ms-settings:personalization-colors",
    "background": "ms-settings:personalization-background",
    "wallpaper": "ms-settings:personalization-background",
    "data usage": "ms-settings:datausage",
    "cellular": "ms-settings:network-cellular",
    "usb": "ms-settings:usb",
    "autoplay": "ms-settings:autoplay",
    "typing": "ms-settings:typing",
    "devices": "ms-settings:bluetooth",
    "battery saver": "ms-settings:batterysaver",
    "captions": "ms-settings:easeofaccess-closedcaptioning",
    "eye control": "ms-settings:easeofaccess-eyecontrol",
    "voice access": "ms-settings:easeofaccess-voiceaccess",
    "text size": "ms-settings:easeofaccess-display",
    "mouse pointer": "ms-settings:easeofaccess-mousepointer",
    # Round5 exact pages (crazy179).
    "power and sleep": "ms-settings:powersleep",
    "power & sleep": "ms-settings:powersleep",
    "sleep": "ms-settings:powersleep",
    "privacy and security": "ms-settings:privacy",
    "privacy & security": "ms-settings:privacy",
    "apps and features": "ms-settings:appsfeatures",
    "printers and scanners": "ms-settings:printers",
    "default app": "ms-settings:defaultapps",
    "default browser": "ms-settings:defaultapps",
    "app permissions": "ms-settings:privacy",
    "permissions": "ms-settings:privacy",
    "permission": "ms-settings:privacy",
    "camera permissions": "ms-settings:privacy-webcam",
    "microphone permissions": "ms-settings:privacy-microphone",
    "mic permissions": "ms-settings:privacy-microphone",
    "location permissions": "ms-settings:privacy-location",
    "background apps": "ms-settings:privacy-backgroundapps",
    "app diagnostics": "ms-settings:privacy-appdiagnostics",
    "diagnostics": "ms-settings:privacy-feedback",
    "diagnostics and feedback": "ms-settings:privacy-feedback",
    "feedback": "ms-settings:privacy-feedback",
    "windows security": "ms-settings:windowsdefender",
    "security": "ms-settings:windowsdefender",
    "defender": "ms-settings:windowsdefender",
    "windows defender": "ms-settings:windowsdefender",
    "firewall": "ms-settings:windowsdefender",
    "device encryption": "ms-settings:deviceencryption",
    "find my device": "ms-settings:findmydevice",
    "for developers": "ms-settings:developers",
    "developer": "ms-settings:developers",
    "windows insider": "ms-settings:windowsinsider",
    "delivery optimization": "ms-settings:delivery-optimization",
    "advanced display": "ms-settings:display-advanced",
    "volume mixer": "ms-settings:apps-volume",
    "audio": "ms-settings:sound",
    "speaker": "ms-settings:sound",
    "network status": "ms-settings:network-status",
    "known networks": "ms-settings:network-wifi",
    "bluetooth devices": "ms-settings:bluetooth",
    # Round6 exact pages (crazy197): category pairs split
    # into fake multi-opens and permission subpages had no
    # landing; each name is one exact page.
    "wireless": "ms-settings:network-wifi",
    "internet": "ms-settings:network",
    "network and internet": "ms-settings:network",
    "bluetooth and devices": "ms-settings:bluetooth",
    "display and brightness": "ms-settings:display",
    "brightness": "ms-settings:display",
    "sound and volume": "ms-settings:sound",
    "output device": "ms-settings:sound",
    "input device": "ms-settings:sound",
    "notifications and actions": "ms-settings:notifications",
    "privacy dashboard": "ms-settings:privacy",
    "contacts permissions": "ms-settings:privacy-contacts",
    "calendar permissions": "ms-settings:privacy-calendar",
    "email permissions": "ms-settings:privacy-email",
    "messaging permissions": "ms-settings:privacy-messaging",
    "phone call permissions": "ms-settings:privacy-phonecalls",
    "phone calls permissions": "ms-settings:privacy-phonecalls",
    "documents permissions": "ms-settings:privacy-documents",
    "pictures permissions": "ms-settings:privacy-pictures",
    "videos permissions": "ms-settings:privacy-videos",
    "file system permissions":
        "ms-settings:privacy-broadfilesystemaccess",
    "voice activation": "ms-settings:privacy-voiceactivation",
    "account info": "ms-settings:privacy-accountinfo",
    "activity history": "ms-settings:privacy-activityhistory",
    "default email": "ms-settings:defaultapps",
    "default pdf": "ms-settings:defaultapps",
    "default music": "ms-settings:defaultapps",
    "default video": "ms-settings:defaultapps",
    "startup programs": "ms-settings:startupapps",
    "startup impact": "ms-settings:startupapps",
    "power mode": "ms-settings:powersleep",
    "battery usage": "ms-settings:batterysaver",
    "sleep timeout": "ms-settings:powersleep",
    "screen timeout": "ms-settings:powersleep",
    "lid close": "ms-settings:powersleep",
    "power button": "ms-settings:powersleep",
    "awaaz": "ms-settings:sound",
    # Round7 exact pages (crazy215): category pairs
    # split into fake multi-opens and subpages had
    # no landing; each name is one exact page.
    "time and language": "ms-settings:dateandtime",
    "language and region": "ms-settings:regionlanguage",
    "region and language": "ms-settings:regionlanguage",
    "update and security": "ms-settings:windowsupdate",
    "email and accounts": "ms-settings:emailandaccounts",
    "family and other users": "ms-settings:otherusers",
    "game mode": "ms-settings:gaming-gamemode",
    "captures": "ms-settings:gaming-gamedvr",
    "xbox networking": "ms-settings:gaming-xboxnetworking",
    "graphics": "ms-settings:display-advancedgraphics",
    "display scale": "ms-settings:display",
    "scaling": "ms-settings:display",
    "resolution": "ms-settings:display",
    "refresh rate": "ms-settings:display-advanced",
    "multiple displays": "ms-settings:display",
    "monitor": "ms-settings:display",
    "mouse speed": "ms-settings:mousetouchpad",
    "pointer speed": "ms-settings:mousetouchpad",
    "touchpad gestures": "ms-settings:devices-touchpad",
    "autocorrect": "ms-settings:typing",
    "spellcheck": "ms-settings:typing",
    "energy saver": "ms-settings:batterysaver",
    "energy recommendations": "ms-settings:batterysaver",
    "hibernate": "ms-settings:powersleep",
    "clipboard history": "ms-settings:clipboard",
    "clipboard sync": "ms-settings:clipboard",
    "dictation": "ms-settings:speech",
    "voice typing": "ms-settings:speech",
    "country or region": "ms-settings:regionlanguage",
    "date format": "ms-settings:regionlanguage",
    "time format": "ms-settings:regionlanguage",
    "video playback": "ms-settings:videoplayback",
    "general privacy": "ms-settings:privacy-general",
    "privacy general": "ms-settings:privacy-general",
    "radios permissions": "ms-settings:privacy-radios",
    "other devices permissions": "ms-settings:privacy-otherdevices",
    "automatic file downloads":
        "ms-settings:privacy-automaticfiledownloads",
    "tasks permissions": "ms-settings:privacy-tasks",
    "eye tracker": "ms-settings:privacy-eyetracker",
    "speech privacy": "ms-settings:privacy-speech",
    "inking": "ms-settings:privacy-speechtyping",
    "typing personalization": "ms-settings:privacy-speechtyping",
    "mono audio": "ms-settings:easeofaccess-audio",
    "hearing devices": "ms-settings:easeofaccess-hearing",
    "visual effects": "ms-settings:easeofaccess-visualeffects",
    "animation effects": "ms-settings:easeofaccess-visualeffects",
    "transparency effects": "ms-settings:easeofaccess-visualeffects",
    "text cursor": "ms-settings:easeofaccess-textcursor",
    "sticky keys": "ms-settings:easeofaccess-keyboard",
    "filter keys": "ms-settings:easeofaccess-keyboard",
    "toggle keys": "ms-settings:easeofaccess-keyboard",
    "on screen keyboard": "ms-settings:easeofaccess-keyboard",
    "live captions": "ms-settings:easeofaccess-closedcaptioning",
    "accent color": "ms-settings:personalization-colors",
    "search permissions": "ms-settings:search-permissions",
    "searching windows": "ms-settings:search",
    "start menu": "ms-settings:personalization-start",
    "network adapter": "ms-settings:network-advancedsettings",
    "adapter options": "ms-settings:network-advancedsettings",
    "advanced network": "ms-settings:network-advancedsettings",
    "dns": "ms-settings:network",
    "ip": "ms-settings:network",
    "manage known networks": "ms-settings:network-wifi",
    "camera devices": "ms-settings:camera",
    "pen and windows ink": "ms-settings:pen",
    "file history": "ms-settings:backup",
    "windows backup": "ms-settings:backup",
    "recovery options": "ms-settings:recovery",
    "troubleshooters": "ms-settings:troubleshoot",
    "app volume": "ms-settings:apps-volume",
    "per app volume": "ms-settings:apps-volume",
    "sound devices": "ms-settings:sound",
    "microphone privacy": "ms-settings:privacy-microphone",
    "camera privacy": "ms-settings:privacy-webcam",
    "location history": "ms-settings:privacy-location",
    "advertising id": "ms-settings:privacy-general",
    "dynamic lock": "ms-settings:signinoptions-dynamiclock",
    "cleanup recommendations": "ms-settings:storagesense",
    "temporary files": "ms-settings:storagesense",
    "storage sense": "ms-settings:storagesense",
    "dark mode": "ms-settings:personalization-colors",
    "screen": "ms-settings:display",
    "bhasha": "ms-settings:regionlanguage",
    "vel": "ms-settings:dateandtime",
    "tarikh": "ms-settings:dateandtime",
    # Round8 exact pages (crazy235): sign-in/hello/
    # biometric, projecting/multitasking, hdr, hotspot/
    # cellular/sharing, accessibility, privacy-general
    # subpages, wi-fi/flight/clock/timezone spellings,
    # default-app associations, gaming captures and
    # account/storage identities had no landing or
    # split into fake multi-opens; one exact page each.
    "about this pc": "ms-settings:about",
    "check for updates": "ms-settings:windowsupdate",
    "windows hello": "ms-settings:signinoptions",
    "password": "ms-settings:signinoptions",
    "pin": "ms-settings:signinoptions",
    "fingerprint": "ms-settings:signinoptions",
    "face recognition": "ms-settings:signinoptions",
    "projecting to this pc": "ms-settings:project",
    "snap windows": "ms-settings:multitasking",
    "alt tab": "ms-settings:multitasking",
    "task view": "ms-settings:multitasking",
    "hdr": "ms-settings:display",
    "auto hdr": "ms-settings:display-advancedgraphics",
    "variable refresh rate": "ms-settings:display-advanced",
    "lid": "ms-settings:powersleep",
    "mobile hotspot": "ms-settings:network-mobilehotspot",
    "sim": "ms-settings:network-cellular",
    "nearby sharing": "ms-settings:crossdevice",
    "phone link": "ms-settings:mobile-devices",
    "your phone": "ms-settings:mobile-devices",
    "casting": "ms-settings:project",
    "wireless display": "ms-settings:project",
    "touch": "ms-settings:devices-touchpad",
    "inking workspace": "ms-settings:pen",
    "contrast": "ms-settings:easeofaccess-highcontrast",
    "closed captions": "ms-settings:easeofaccess-closedcaptioning",
    "subtitles": "ms-settings:easeofaccess-closedcaptioning",
    "spatial sound": "ms-settings:sound",
    "sound output": "ms-settings:sound",
    "sound input": "ms-settings:sound",
    "webcam": "ms-settings:privacy-webcam",
    "quiet hours": "ms-settings:quiethours",
    "emoji": "ms-settings:typing",
    "suggestions": "ms-settings:privacy-general",
    "recommendations": "ms-settings:privacy-general",
    "advertising": "ms-settings:privacy-general",
    "app launch tracking": "ms-settings:privacy-general",
    "music library": "ms-settings:privacy-musiclibrary",
    "downloads permissions": "ms-settings:privacy-downloadsfolder",
    "bluetooth permissions": "ms-settings:privacy-radios",
    "wi fi": "ms-settings:network-wifi",
    "flight mode": "ms-settings:network-airplanemode",
    "clock": "ms-settings:dateandtime",
    "timezone": "ms-settings:dateandtime",
    "time zone": "ms-settings:dateandtime",
    "regional format": "ms-settings:regionlanguage",
    "speech language": "ms-settings:speech",
    "keyboard layout": "ms-settings:regionlanguage",
    "input method": "ms-settings:regionlanguage",
    "file associations": "ms-settings:defaultapps",
    "protocol": "ms-settings:defaultapps",
    "autoplay devices": "ms-settings:autoplay",
    "scanners": "ms-settings:printers",
    "trackpad": "ms-settings:devices-touchpad",
    "scroll": "ms-settings:mousetouchpad",
    "cursor": "ms-settings:easeofaccess-mousepointer",
    "pointer": "ms-settings:easeofaccess-mousepointer",
    "game dvr": "ms-settings:gaming-gamedvr",
    "game captures": "ms-settings:gaming-gamedvr",
    "gaming features": "ms-settings:gaming-gamebar",
    "virus protection": "ms-settings:windowsdefender",
    "guest account": "ms-settings:otherusers",
    "work account": "ms-settings:workplace",
    "school account": "ms-settings:workplace",
    "microsoft account": "ms-settings:emailandaccounts",
    "local account": "ms-settings:yourinfo",
    "disk": "ms-settings:storagesense",
    "drive": "ms-settings:storagesense",
    "programs": "ms-settings:appsfeatures",
    "system": "ms-settings:about",
    # Round9 exact pages (crazy251): update/security/
    # sign-in/accessibility/language/sound/storage/sharing/
    # account/gaming/personalization/power subpages had no
    # landing or split into fake multi-opens (disks and
    # volumes); one exact page each.
    "add remove programs": "ms-settings:appsfeatures",
    "windows features": "ms-settings:optionalfeatures",
    "turn windows features": "ms-settings:optionalfeatures",
    "system info": "ms-settings:about",
    "system information": "ms-settings:about",
    "device specifications": "ms-settings:about",
    "windows specifications": "ms-settings:about",
    "rename pc": "ms-settings:about",
    "device name": "ms-settings:about",
    "product key": "ms-settings:activation",
    "activation status": "ms-settings:activation",
    "update history": "ms-settings:windowsupdate",
    "windows update history": "ms-settings:windowsupdate",
    "optional updates": "ms-settings:windowsupdate",
    "driver updates": "ms-settings:windowsupdate",
    "advanced update": "ms-settings:windowsupdate",
    "pause updates": "ms-settings:windowsupdate",
    "network reset": "ms-settings:network-status",
    "reset pc": "ms-settings:recovery",
    "fresh start": "ms-settings:recovery",
    "advanced startup": "ms-settings:recovery",
    "startup repair": "ms-settings:recovery",
    "ransomware protection": "ms-settings:windowsdefender",
    "controlled folder access": "ms-settings:windowsdefender",
    "smartscreen": "ms-settings:windowsdefender",
    "app browser control": "ms-settings:windowsdefender",
    "exploit protection": "ms-settings:windowsdefender",
    "core isolation": "ms-settings:windowsdefender",
    "memory integrity": "ms-settings:windowsdefender",
    "tamper protection": "ms-settings:windowsdefender",
    "real time protection": "ms-settings:windowsdefender",
    "cloud protection": "ms-settings:windowsdefender",
    "scan": "ms-settings:windowsdefender",
    "quarantine": "ms-settings:windowsdefender",
    "protection history": "ms-settings:windowsdefender",
    "account protection": "ms-settings:windowsdefender",
    "security key": "ms-settings:signinoptions",
    "picture password": "ms-settings:signinoptions",
    "windows hello pin": "ms-settings:signinoptions",
    "lock screen apps": "ms-settings:personalization-lock",
    "screensaver": "ms-settings:themes",
    "screen saver": "ms-settings:themes",
    "desktop icons": "ms-settings:themes",
    "mouse buttons": "ms-settings:mousetouchpad",
    "double click": "ms-settings:mousetouchpad",
    "wheel": "ms-settings:mousetouchpad",
    "touchpad sensitivity": "ms-settings:devices-touchpad",
    "gestures": "ms-settings:devices-touchpad",
    "pen shortcuts": "ms-settings:pen",
    "handwriting": "ms-settings:pen",
    "speech recognition": "ms-settings:speech",
    "text suggestions": "ms-settings:typing",
    "multilingual text": "ms-settings:typing",
    "language pack": "ms-settings:regionlanguage",
    "preferred languages": "ms-settings:regionlanguage",
    "display language": "ms-settings:regionlanguage",
    "windows display language": "ms-settings:regionlanguage",
    "currency": "ms-settings:regionlanguage",
    "number format": "ms-settings:regionlanguage",
    "first day of week": "ms-settings:regionlanguage",
    "additional clocks": "ms-settings:dateandtime",
    "internet time": "ms-settings:dateandtime",
    "daylight saving": "ms-settings:dateandtime",
    "auto time zone": "ms-settings:dateandtime",
    "set time automatically": "ms-settings:dateandtime",
    "microphone array": "ms-settings:sound",
    "headphones": "ms-settings:sound",
    "earbuds": "ms-settings:sound",
    "bluetooth audio": "ms-settings:sound",
    "sound enhancements": "ms-settings:sound",
    "audio enhancements": "ms-settings:sound",
    "loudness": "ms-settings:sound",
    "bass boost": "ms-settings:sound",
    "microphone boost": "ms-settings:sound",
    "app execution aliases": "ms-settings:appsfeatures",
    "archive apps": "ms-settings:appsfeatures",
    "app sizes": "ms-settings:appsfeatures",
    "storage usage": "ms-settings:storagesense",
    "disks volumes": "ms-settings:storagesense",
    "disks and volumes": "ms-settings:storagesense",
    "removable storage": "ms-settings:usb",
    "usb drives": "ms-settings:usb",
    "autoplay removable": "ms-settings:autoplay",
    "default storage": "ms-settings:storagesense",
    "save locations": "ms-settings:storagesense",
    "where new content": "ms-settings:storagesense",
    "offline files": "ms-settings:sync",
    "sync center": "ms-settings:sync",
    "work folders": "ms-settings:sync",
    "shared folders": "ms-settings:network-status",
    "network sharing": "ms-settings:network-status",
    "file sharing": "ms-settings:network-status",
    "printer sharing": "ms-settings:network-status",
    "public folder": "ms-settings:network-status",
    "media streaming": "ms-settings:network-status",
    "remote assistance": "ms-settings:remotedesktop",
    "remote": "ms-settings:remotedesktop",
    "user accounts": "ms-settings:otherusers",
    "family safety": "ms-settings:family-group",
    "parental controls": "ms-settings:family-group",
    "child account": "ms-settings:family-group",
    "kiosk": "ms-settings:otherusers",
    "assigned access": "ms-settings:otherusers",
    "tablet mode": "ms-settings:tabletmode",
    "rotation": "ms-settings:display",
    "orientation": "ms-settings:display",
    "landscape": "ms-settings:display",
    "portrait": "ms-settings:display",
    "night light schedule": "ms-settings:nightlight",
    "color calibration": "ms-settings:display",
    "display calibration": "ms-settings:display",
    "clear type": "ms-settings:fonts",
    "font smoothing": "ms-settings:fonts",
    "hdr video": "ms-settings:videoplayback",
    "dolby vision": "ms-settings:videoplayback",
    "dolby atmos": "ms-settings:sound",
    "spatial audio": "ms-settings:sound",
    "windows sonic": "ms-settings:sound",
    "headphone virtualization": "ms-settings:sound",
    "gpu": "ms-settings:display-advancedgraphics",
    "graphics performance": "ms-settings:display-advancedgraphics",
    "hardware accelerated gpu": "ms-settings:display-advancedgraphics",
    "variable refresh": "ms-settings:display-advanced",
    "xbox": "ms-settings:gaming-gamebar",
    "game bar shortcuts": "ms-settings:gaming-gamebar",
    "captures folder": "ms-settings:gaming-gamedvr",
    "recordings": "ms-settings:gaming-gamedvr",
    "background recording": "ms-settings:gaming-gamedvr",
    "mouse keys": "ms-settings:easeofaccess-mouse",
    "high contrast themes": "ms-settings:easeofaccess-highcontrast",
    "color blindness": "ms-settings:easeofaccess-colorfilter",
    "magnifier zoom": "ms-settings:easeofaccess-magnifier",
    "focus sessions": "ms-settings:quiethours",
    "focus timer": "ms-settings:quiethours",
    "widgets": "ms-settings:taskbar",
    "weather": "ms-settings:taskbar",
    "news": "ms-settings:taskbar",
    "copilot": "ms-settings:privacy",
    "recall": "ms-settings:privacy",
    "windows studio effects": "ms-settings:camera",
    "studio effects": "ms-settings:camera",
    "eye contact": "ms-settings:camera",
    "background blur": "ms-settings:camera",
    "auto framing": "ms-settings:camera",
    "voice focus": "ms-settings:camera",
    "caption style": "ms-settings:easeofaccess-closedcaptioning",
    "subtitles style": "ms-settings:easeofaccess-closedcaptioning",
    "hearing aid": "ms-settings:easeofaccess-hearing",
    "mono": "ms-settings:easeofaccess-audio",
    "visual alerts": "ms-settings:easeofaccess-visualeffects",
    "snap layouts": "ms-settings:multitasking",
    "snap assist": "ms-settings:multitasking",
    "snap groups": "ms-settings:multitasking",
    "window snapping": "ms-settings:multitasking",
    "title bar shake": "ms-settings:multitasking",
    "aero shake": "ms-settings:multitasking",
    "virtual desktops": "ms-settings:multitasking",
    "timeline": "ms-settings:multitasking",
    "taskbar behaviors": "ms-settings:taskbar",
    "system tray": "ms-settings:taskbar",
    "overflow": "ms-settings:taskbar",
    "notification area": "ms-settings:taskbar",
    "quick": "ms-settings:notifications",
    "action center": "ms-settings:notifications",
    "start folders": "ms-settings:personalization-start",
    "recent apps": "ms-settings:personalization-start",
    "most used apps": "ms-settings:personalization-start",
    "search history": "ms-settings:search-permissions",
    "cloud search": "ms-settings:search-permissions",
    "safe search": "ms-settings:search-permissions",
    "search highlights": "ms-settings:search",
    "windows search": "ms-settings:search",
    "indexing": "ms-settings:search",
    "recycle bin": "ms-settings:storagesense",
    "desktop background": "ms-settings:personalization-background",
    "slideshow": "ms-settings:personalization-background",
    "spotlight": "ms-settings:personalization-lock",
    "windows spotlight": "ms-settings:personalization-lock",
    "accent": "ms-settings:personalization-colors",
    "transparency": "ms-settings:personalization-colors",
    "animations": "ms-settings:easeofaccess-visualeffects",
    "battery health": "ms-settings:batterysaver",
    "charging": "ms-settings:batterysaver",
    "optimized charging": "ms-settings:batterysaver",
    "smart charging": "ms-settings:batterysaver",
    "power plan": "ms-settings:powersleep",
    "power plans": "ms-settings:powersleep",
    "balanced power": "ms-settings:powersleep",
    "high performance": "ms-settings:powersleep",
    "fast startup": "ms-settings:powersleep",
    "hybrid sleep": "ms-settings:powersleep",
    "hibernation": "ms-settings:powersleep",
    "wake timers": "ms-settings:powersleep",
    # Round10 exact pages (crazy269): update/store/
    # sign-in/taskbar/start/mode/mouse/touchpad/typing/
    # audio/display/battery/storage/device/network/
    # cellular/location/privacy/speech/accessibility/
    # optional-feature/developer/insider/troubleshoot/
    # account/sync/family/language/time/search/presence/
    # brightness/usb/default/maps/cross-device/project/
    # clipboard/voice/caption/hello/personalization/
    # notification/power/sharing/remote/defender subpages
    # had no landing; one exact page each.
    "installed updates": "ms-settings:windowsupdate",
    "feature update": "ms-settings:windowsupdate",
    "quality update": "ms-settings:windowsupdate",
    "microsoft store": "ms-settings:appsfeatures",
    "store apps": "ms-settings:appsfeatures",
    "app updates": "ms-settings:appsfeatures",
    "signin options": "ms-settings:signinoptions",
    "require sign in": "ms-settings:signinoptions",
    "priority notifications": "ms-settings:notifications",
    "automatic rules": "ms-settings:quiethours",
    "taskbar corner icons": "ms-settings:taskbar",
    "taskbar corner overflow": "ms-settings:taskbar",
    "pen menu": "ms-settings:pen",
    "touch keyboard": "ms-settings:typing",
    "virtual touchpad": "ms-settings:devices-touchpad",
    "start layout": "ms-settings:personalization-start",
    "pinned apps": "ms-settings:personalization-start",
    "recommended section": "ms-settings:personalization-start",
    "choose your mode": "ms-settings:personalization-colors",
    "app mode": "ms-settings:personalization-colors",
    "windows mode": "ms-settings:personalization-colors",
    "background picture": "ms-settings:personalization-background",
    "lock screen status": "ms-settings:personalization-lock",
    "lock screen picture": "ms-settings:personalization-lock",
    "mouse primary button": "ms-settings:mousetouchpad",
    "scroll lines": "ms-settings:mousetouchpad",
    "inactive windows scroll": "ms-settings:mousetouchpad",
    "touchpad taps": "ms-settings:devices-touchpad",
    "three finger gestures": "ms-settings:devices-touchpad",
    "four finger gestures": "ms-settings:devices-touchpad",
    "typing insights": "ms-settings:typing",
    "hardware keyboard": "ms-settings:typing",
    "onscreen keyboard": "ms-settings:easeofaccess-keyboard",
    "pen feedback": "ms-settings:pen",
    "audio output": "ms-settings:sound",
    "audio input": "ms-settings:sound",
    "microphone volume": "ms-settings:sound",
    "speaker volume": "ms-settings:sound",
    "stereo mix": "ms-settings:sound",
    "line in": "ms-settings:sound",
    "night light strength": "ms-settings:nightlight",
    "color profile": "ms-settings:display",
    "icc profile": "ms-settings:display",
    "hdr display": "ms-settings:display",
    "auto color management": "ms-settings:display",
    "battery saver threshold": "ms-settings:batterysaver",
    "power usage": "ms-settings:batterysaver",
    "energy usage": "ms-settings:batterysaver",
    "storage spaces": "ms-settings:storagesense",
    "disk cleanup": "ms-settings:storagesense",
    "backup options": "ms-settings:backup",
    "restore files": "ms-settings:backup",
    "system restore point": "ms-settings:recovery",
    "connected devices": "ms-settings:bluetooth",
    "add device": "ms-settings:bluetooth",
    "add printer": "ms-settings:printers",
    "printer properties": "ms-settings:printers",
    "bluetooth discoverable": "ms-settings:bluetooth",
    "random hardware addresses": "ms-settings:network-wifi",
    "metered connection": "ms-settings:datausage",
    "data limit": "ms-settings:datausage",
    "proxy setup script": "ms-settings:network-proxy",
    "automatic proxy": "ms-settings:network-proxy",
    "network profile": "ms-settings:network-status",
    "public network": "ms-settings:network-status",
    "private network": "ms-settings:network-status",
    "cellular data": "ms-settings:network-cellular",
    "esim": "ms-settings:network-cellular",
    "sim pin": "ms-settings:network-cellular",
    "location default": "ms-settings:privacy-location",
    "geofencing": "ms-settings:privacy-location",
    "feedback frequency": "ms-settings:privacy-feedback",
    "tailored experiences": "ms-settings:privacy-general",
    "speech voices": "ms-settings:speech",
    "text to speech": "ms-settings:speech",
    "magnifier lens": "ms-settings:easeofaccess-magnifier",
    "keyboard accessibility": "ms-settings:easeofaccess-keyboard",
    "mouse accessibility": "ms-settings:easeofaccess-mouse",
    "windows sandbox": "ms-settings:optionalfeatures",
    "hyper v": "ms-settings:optionalfeatures",
    "virtual machine platform": "ms-settings:optionalfeatures",
    "wsl": "ms-settings:optionalfeatures",
    "windows subsystem linux": "ms-settings:optionalfeatures",
    "containers": "ms-settings:optionalfeatures",
    "developer mode": "ms-settings:developers",
    "insider preview builds": "ms-settings:windowsinsider",
    "delivery optimization advanced": "ms-settings:delivery-optimization",
    "troubleshoot network": "ms-settings:troubleshoot",
    "troubleshoot audio": "ms-settings:troubleshoot",
    "activation troubleshoot": "ms-settings:activation",
    "account picture": "ms-settings:yourinfo",
    "calendar accounts": "ms-settings:emailandaccounts",
    "contacts accounts": "ms-settings:emailandaccounts",
    "sync your": "ms-settings:sync",
    "family members": "ms-settings:family-group",
    "other people": "ms-settings:otherusers",
    "passwordless": "ms-settings:signinoptions",
    "language options": "ms-settings:regionlanguage",
    "speech pack": "ms-settings:speech",
    "measurement system": "ms-settings:regionlanguage",
    "calendar format": "ms-settings:regionlanguage",
    "week starts": "ms-settings:regionlanguage",
    "time sync": "ms-settings:dateandtime",
    "sync clock": "ms-settings:dateandtime",
    "time server": "ms-settings:dateandtime",
    "enhanced search": "ms-settings:search",
    "classic search": "ms-settings:search",
    "find my files": "ms-settings:search",
    "presence sensing": "ms-settings:privacy",
    "wake on approach": "ms-settings:privacy",
    "lock on leave": "ms-settings:privacy",
    "adaptive brightness": "ms-settings:display",
    "content adaptive brightness": "ms-settings:display",
    "usb notifications": "ms-settings:usb",
    "autoplay defaults": "ms-settings:autoplay",
    "default apps by file type": "ms-settings:defaultapps",
    "offline maps download": "ms-settings:maps",
    "maps updates": "ms-settings:maps",
    "cross device copy paste": "ms-settings:crossdevice",
    "resume apps": "ms-settings:crossdevice",
    "miracast": "ms-settings:project",
    "cast": "ms-settings:project",
    "suggested actions": "ms-settings:clipboard",
    "voice access commands": "ms-settings:easeofaccess-voiceaccess",
    "live captions language": "ms-settings:easeofaccess-closedcaptioning",
    "windows hello face": "ms-settings:signinoptions",
    "hello fingerprint": "ms-settings:signinoptions",
    "fido key": "ms-settings:signinoptions",
    "screensaver timeout": "ms-settings:themes",
    "desktop icon": "ms-settings:themes",
    "taskbar search box": "ms-settings:taskbar",
    "taskbar alignment": "ms-settings:taskbar",
    "taskbar badges": "ms-settings:taskbar",
    "start recommended": "ms-settings:personalization-start",
    "widgets board": "ms-settings:taskbar",
    "notification banners": "ms-settings:notifications",
    "notification sounds": "ms-settings:notifications",
    "app notifications": "ms-settings:notifications",
    "energy saver threshold": "ms-settings:batterysaver",
    "display sleep": "ms-settings:powersleep",
    "pc sleep": "ms-settings:powersleep",
    "network discovery": "ms-settings:network-status",
    "remote desktop users": "ms-settings:remotedesktop",
    "smart app control": "ms-settings:windowsdefender",
    "reputation based protection": "ms-settings:windowsdefender",
    "potentially unwanted apps": "ms-settings:windowsdefender",
    "attack surface reduction": "ms-settings:windowsdefender",
    "defender offline scan": "ms-settings:windowsdefender",
    "full scan": "ms-settings:windowsdefender",
    "quick scan": "ms-settings:windowsdefender",
    "custom scan": "ms-settings:windowsdefender",
    "firewall inbound": "ms-settings:windowsdefender",
    "firewall outbound": "ms-settings:windowsdefender",
    "domain firewall": "ms-settings:windowsdefender",
    "private firewall": "ms-settings:windowsdefender",
    "public firewall": "ms-settings:windowsdefender",
    "protection updates": "ms-settings:windowsdefender",
    "vulnerable driver blocklist": "ms-settings:windowsdefender",
    "kernel stack protection": "ms-settings:windowsdefender",
    "lsa protection": "ms-settings:windowsdefender",
    # Round11 exact pages (crazy304): update/device/
    # terminal/lock/theme/pointer/touchpad/pen/voice/
    # audio/display/battery/storage/device/network/
    # cellular/camera/privacy/accessibility/optional/
    # insider/troubleshoot/account/language/search/
    # presence/sign-in/taskbar/notification/desktop/
    # gpu/emoji/location/dnd subpages had no landing;
    # one exact page each (dnd is notifications,
    # distinct from the quiethours focus page).
    "windows update pause": "ms-settings:windowsupdate",
    "update restart": "ms-settings:windowsupdate",
    "restart options": "ms-settings:windowsupdate",
    "active hours": "ms-settings:windowsupdate",
    "update notifications": "ms-settings:windowsupdate",
    "metered updates": "ms-settings:windowsupdate",
    "delivery optimization download": "ms-settings:delivery-optimization",
    "device installation": "ms-settings:bluetooth",
    "driver installation": "ms-settings:windowsupdate",
    "app execution": "ms-settings:appsfeatures",
    "app aliases": "ms-settings:appsfeatures",
    "default terminal": "ms-settings:developers",
    "terminal": "ms-settings:developers",
    "console": "ms-settings:developers",
    "startup delay": "ms-settings:startupapps",
    "lock screen widgets": "ms-settings:personalization-lock",
    "lock screen notifications": "ms-settings:personalization-lock",
    "desktop wallpaper": "ms-settings:personalization-background",
    "theme colors": "ms-settings:personalization-colors",
    "dark theme": "ms-settings:personalization-colors",
    "light theme": "ms-settings:personalization-colors",
    "mouse pointer size": "ms-settings:easeofaccess-mousepointer",
    "pointer trails": "ms-settings:mousetouchpad",
    "mouse precision": "ms-settings:mousetouchpad",
    "touchpad scrolling": "ms-settings:devices-touchpad",
    "touchpad pinch": "ms-settings:devices-touchpad",
    "pen button": "ms-settings:pen",
    "pen pressure": "ms-settings:pen",
    "ink": "ms-settings:pen",
    "handwriting panel": "ms-settings:pen",
    "voice input": "ms-settings:speech",
    "speaker properties": "ms-settings:sound",
    "headphone properties": "ms-settings:sound",
    "equalizer": "ms-settings:sound",
    "display orientation": "ms-settings:display",
    "display rotation": "ms-settings:display",
    "brightness schedule": "ms-settings:display",
    "battery percentage": "ms-settings:batterysaver",
    "battery icon": "ms-settings:batterysaver",
    "storage cleanup": "ms-settings:storagesense",
    "temporary files cleanup": "ms-settings:storagesense",
    "bluetooth pairing": "ms-settings:bluetooth",
    "paired devices": "ms-settings:bluetooth",
    "printer queue": "ms-settings:printers",
    "scanner": "ms-settings:printers",
    "fax": "ms-settings:printers",
    "wifi properties": "ms-settings:network-wifi",
    "ethernet properties": "ms-settings:network-ethernet",
    "ipv4": "ms-settings:network",
    "ipv6": "ms-settings:network",
    "hotspot band": "ms-settings:network-mobilehotspot",
    "vpn connection": "ms-settings:network-vpn",
    "cellular roaming": "ms-settings:network-cellular",
    "data roaming": "ms-settings:network-cellular",
    "camera roll": "ms-settings:camera",
    "diagnostic data": "ms-settings:privacy-feedback",
    "inking typing": "ms-settings:privacy-speechtyping",
    "narrator voice": "ms-settings:easeofaccess-narrator",
    "narrator speed": "ms-settings:easeofaccess-narrator",
    "captions style": "ms-settings:easeofaccess-closedcaptioning",
    "text cursor indicator": "ms-settings:easeofaccess-textcursor",
    "sandbox": "ms-settings:optionalfeatures",
    "hypervisor": "ms-settings:optionalfeatures",
    "virtualization": "ms-settings:optionalfeatures",
    "insider": "ms-settings:windowsinsider",
    "preview builds": "ms-settings:windowsinsider",
    "recommended troubleshooters": "ms-settings:troubleshoot",
    "activation key": "ms-settings:activation",
    "account sync": "ms-settings:sync",
    "input language": "ms-settings:regionlanguage",
    "search indexing": "ms-settings:search",
    "presence": "ms-settings:privacy",
    "fingerprint sign in": "ms-settings:signinoptions",
    "face sign in": "ms-settings:signinoptions",
    "pin sign in": "ms-settings:signinoptions",
    "taskbar icons": "ms-settings:taskbar",
    "notification center": "ms-settings:notifications",
    "news widgets": "ms-settings:taskbar",
    "weather widget": "ms-settings:taskbar",
    "virtual desktop": "ms-settings:multitasking",
    "gpu scheduling": "ms-settings:display-advancedgraphics",
    "emoji panel": "ms-settings:typing",
    "location tracking": "ms-settings:privacy-location",
    "dnd": "ms-settings:notifications",
    "device": "ms-settings:bluetooth",
    "otherusers": "ms-settings:otherusers",
    "account": "ms-settings:emailandaccounts",
    # Round12 exact pages (crazy322): update/ai/recall/
    # network/cast/color/sound/battery/storage/default/
    # keyboard/cursor/pointer/touchpad/pen/accessibility/
    # dnd-automatic/taskbar/start/lock/passkey/privacy/
    # diagnostics/maps/phone/project/remote/gaming/
    # developer/insider/activation/troubleshoot/
    # recovery/backup/about/copilot/camera/hdr/gpu/
    # audio-device/cursor/pointer/click/handwriting/
    # voice/eye/desktop/wallpaper/theme/battery/power/
    # lan/bridge/ip/mac/hotspot/vpn/proxy/shutter/bing/
    # sudo/long-paths/portal/console/capture/xbox
    # subpages had no landing; one exact page each
    # (dnd-automatic is notifications, distinct from
    # quiet hours, the reminder feature not present).
    "about windows edition": "ms-settings:about",
    "account recovery": "ms-settings:emailandaccounts",
    "activation digital license": "ms-settings:activation",
    "advanced color": "ms-settings:display",
    "ai components": "ms-settings:appsfeatures",
    "app volume mixer": "ms-settings:apps-volume",
    "audio device": "ms-settings:sound",
    "backup onedrive": "ms-settings:backup",
    "banner notifications": "ms-settings:notifications",
    "battery saver automatic": "ms-settings:batterysaver",
    "battery usage by app": "ms-settings:batterysaver",
    "bing search": "ms-settings:search",
    "bit depth": "ms-settings:sound",
    "bluetooth file transfer": "ms-settings:bluetooth",
    "camera privacy shutter": "ms-settings:privacy-webcam",
    "captions font": "ms-settings:easeofaccess-closedcaptioning",
    "capture audio": "ms-settings:gaming-gamedvr",
    "charging limit": "ms-settings:batterysaver",
    "click lock": "ms-settings:mousetouchpad",
    "color filter intensity": "ms-settings:easeofaccess-colorfilter",
    "color management": "ms-settings:display",
    "communication device": "ms-settings:sound",
    "copilot key": "ms-settings:typing",
    "creative filters": "ms-settings:camera",
    "cursor blink": "ms-settings:easeofaccess-textcursor",
    "cursor indicator color": "ms-settings:easeofaccess-textcursor",
    "default mail app": "ms-settings:defaultapps",
    "default maps app": "ms-settings:defaultapps",
    "default music player": "ms-settings:defaultapps",
    "default photo viewer": "ms-settings:defaultapps",
    "default playback device": "ms-settings:sound",
    "default recording device": "ms-settings:sound",
    "default video player": "ms-settings:defaultapps",
    "desktop icons size": "ms-settings:themes",
    "developer device portal": "ms-settings:developers",
    "developer long paths": "ms-settings:developers",
    "developer sudo": "ms-settings:developers",
    "device portal": "ms-settings:developers",
    "diagnostics viewer": "ms-settings:privacy-feedback",
    "disk properties": "ms-settings:storagesense",
    "dnd automatic": "ms-settings:notifications",
    "dns over https": "ms-settings:network",
    "do not disturb automatic": "ms-settings:notifications",
    "eye control calibration": "ms-settings:easeofaccess-eyecontrol",
    "feature experience pack": "ms-settings:windowsupdate",
    "feedback hub": "ms-settings:privacy-feedback",
    "filter keys shortcut": "ms-settings:easeofaccess-keyboard",
    "game bar widget": "ms-settings:gaming-gamebar",
    "gaming capture audio": "ms-settings:gaming-gamedvr",
    "gpu preference": "ms-settings:display-advancedgraphics",
    "graphics preference": "ms-settings:display-advancedgraphics",
    "handwriting recognition": "ms-settings:pen",
    "hdr calibration": "ms-settings:display",
    "high contrast shortcut": "ms-settings:easeofaccess-highcontrast",
    "hotspot share": "ms-settings:network-mobilehotspot",
    "insider channel": "ms-settings:windowsinsider",
    "installed apps size": "ms-settings:appsfeatures",
    "ip forwarding": "ms-settings:network-advancedsettings",
    "key repeat delay": "ms-settings:typing",
    "keyboard repeat": "ms-settings:typing",
    "legacy console": "ms-settings:developers",
    "live captions microphone": "ms-settings:easeofaccess-closedcaptioning",
    "lock screen slideshow": "ms-settings:personalization-lock",
    "lock screen timeout": "ms-settings:personalization-lock",
    "long paths": "ms-settings:developers",
    "magic packet": "ms-settings:network-ethernet",
    "magnifier follow": "ms-settings:easeofaccess-magnifier",
    "maps download region": "ms-settings:maps",
    "mobile device photos": "ms-settings:mobile-devices",
    "mouse pointer color": "ms-settings:easeofaccess-mousepointer",
    "mouse wheel": "ms-settings:mousetouchpad",
    "narrator shortcut": "ms-settings:easeofaccess-narrator",
    "network bridge": "ms-settings:network-advancedsettings",
    "notification history": "ms-settings:notifications",
    "notification priority apps": "ms-settings:notifications",
    "passkey": "ms-settings:signinoptions",
    "password expiry": "ms-settings:signinoptions",
    "pen eraser": "ms-settings:pen",
    "pen tilt": "ms-settings:pen",
    "phone link notifications": "ms-settings:mobile-devices",
    "pointer shadow": "ms-settings:mousetouchpad",
    "portrait light": "ms-settings:camera",
    "power plan balanced": "ms-settings:powersleep",
    "preview build channel": "ms-settings:windowsinsider",
    "privacy documents": "ms-settings:privacy-documents",
    "privacy downloads folder": "ms-settings:privacy-downloadsfolder",
    "privacy pictures library": "ms-settings:privacy-pictures",
    "private dns": "ms-settings:network",
    "product key change": "ms-settings:activation",
    "projecting permissions": "ms-settings:project",
    "proxy bypass": "ms-settings:network-proxy",
    "quick share": "ms-settings:crossdevice",
    "random mac": "ms-settings:network-wifi",
    "recall snapshots": "ms-settings:privacy",
    "recovery go back": "ms-settings:recovery",
    "recovery uninstall update": "ms-settings:recovery",
    "remote desktop port": "ms-settings:remotedesktop",
    "reset this pc options": "ms-settings:recovery",
    "sample rate": "ms-settings:sound",
    "sound": "ms-settings:sound",
    "sound mixer": "ms-settings:apps-volume",
    "start all apps": "ms-settings:personalization-start",
    "static ip": "ms-settings:network",
    "sticky keys shortcut": "ms-settings:easeofaccess-keyboard",
    "storage devices": "ms-settings:storagesense",
    "sudo": "ms-settings:developers",
    "taskbar auto hide": "ms-settings:taskbar",
    "taskbar clock": "ms-settings:taskbar",
    "taskbar combine buttons": "ms-settings:taskbar",
    "taskbar search icon": "ms-settings:taskbar",
    "taskbar seconds": "ms-settings:taskbar",
    "text cursor thickness": "ms-settings:easeofaccess-textcursor",
    "theme schedule": "ms-settings:personalization-colors",
    "touchpad palm rejection": "ms-settings:devices-touchpad",
    "troubleshoot bluetooth": "ms-settings:troubleshoot",
    "troubleshoot camera": "ms-settings:troubleshoot",
    "troubleshoot keyboard": "ms-settings:troubleshoot",
    "troubleshoot microphone": "ms-settings:troubleshoot",
    "troubleshoot printer": "ms-settings:troubleshoot",
    "troubleshoot windows update": "ms-settings:troubleshoot",
    "update download": "ms-settings:windowsupdate",
    "update install": "ms-settings:windowsupdate",
    "voice access shortcut": "ms-settings:easeofaccess-voiceaccess",
    "vpn kill switch": "ms-settings:network-vpn",
    "wake on lan": "ms-settings:network-ethernet",
    "wallpaper slideshow": "ms-settings:personalization-background",
    "wifi direct": "ms-settings:bluetooth",
    "windows backup app": "ms-settings:backup",
    "wireless display adapter": "ms-settings:project",
    "xbox networking fix": "ms-settings:gaming-xboxnetworking",
    # Round13 exact pages (crazy340): network/dialup/
    # dnd-submode/sounds/calendar/time/hello/encryption/
    # audio/typing/printer/privacy/workplace/developer/
    # project/cross-device/maps/accounts/cellular/
    # display/cursor/finger/accessibility/snap/gaming/
    # defaults/badges/sensing/security/update/delivery/
    # restart/preview/about/energy/cleanup/volume/proxy
    # subpages had no landing; one exact page each
    # (priority/alarms-only is notifications, distinct
    # from quiet hours, the absent reminder feature).
    "about pc": "ms-settings:about",
    "active hours": "ms-settings:windowsupdate",
    "advanced options": "ms-settings:windowsupdate",
    "alarms only": "ms-settings:notifications",
    "alt tab": "ms-settings:multitasking",
    "apn": "ms-settings:network-cellular",
    "app defaults": "ms-settings:defaultapps",
    "app execution aliases": "ms-settings:appsfeatures",
    "audio accessibility": "ms-settings:easeofaccess-audio",
    "automatic time": "ms-settings:dateandtime",
    "calendar sync": "ms-settings:privacy-calendar",
    "captures folder": "ms-settings:gaming-gamedvr",
    "cleanup": "ms-settings:storagesense",
    "cleanup schedule": "ms-settings:storagesense",
    "control center": "ms-settings:notifications",
    "cross device": "ms-settings:crossdevice",
    "cursor size": "ms-settings:easeofaccess-mousepointer",
    "data saver": "ms-settings:datausage",
    "default browser chrome": "ms-settings:defaultapps",
    "default printer": "ms-settings:printers",
    "delivery": "ms-settings:delivery-optimization",
    "delivery optimization": "ms-settings:delivery-optimization",
    "developers": "ms-settings:developers",
    "developers mode": "ms-settings:developers",
    "device performance": "ms-settings:windowsdefender",
    "device security": "ms-settings:windowsdefender",
    "dialup": "ms-settings:network-dialup",
    "display advanced": "ms-settings:display-advanced",
    "downloads cleanup": "ms-settings:storagesense",
    "echo cancellation": "ms-settings:sound",
    "email account": "ms-settings:emailandaccounts",
    "email accounts": "ms-settings:emailandaccounts",
    "encryption": "ms-settings:deviceencryption",
    "energy": "ms-settings:powersleep",
    "face": "ms-settings:signinoptions",
    "facial recognition": "ms-settings:signinoptions",
    "family options": "ms-settings:family-group",
    "firewall network": "ms-settings:windowsdefender",
    "four finger": "ms-settings:devices-touchpad",
    "four finger gesture": "ms-settings:devices-touchpad",
    "gaming keyboard": "ms-settings:gaming-gamebar",
    "hearing": "ms-settings:easeofaccess-hearing",
    "hearing aid": "ms-settings:easeofaccess-hearing",
    "hello": "ms-settings:signinoptions",
    "iris": "ms-settings:signinoptions",
    "iris unlock": "ms-settings:signinoptions",
    "known networks": "ms-settings:network-wifi",
    "light mode": "ms-settings:personalization-colors",
    "location privacy": "ms-settings:privacy-location",
    "loudness equalization": "ms-settings:sound",
    "maps": "ms-settings:maps",
    "maps offline": "ms-settings:maps",
    "mic boost": "ms-settings:sound",
    "mic privacy": "ms-settings:privacy-microphone",
    "mouse gaming": "ms-settings:mousetouchpad",
    "multitasking snap": "ms-settings:multitasking",
    "network name": "ms-settings:network-status",
    "network reset": "ms-settings:network-status",
    "noise suppression": "ms-settings:sound",
    "notification badges": "ms-settings:notifications",
    "notification center": "ms-settings:notifications",
    "notification sounds": "ms-settings:notifications",
    "pc nav": "ms-settings:about",
    "preview": "ms-settings:windowsinsider",
    "priority only": "ms-settings:notifications",
    "project": "ms-settings:project",
    "proxy server": "ms-settings:network-proxy",
    "recycle bin": "ms-settings:storagesense",
    "rename pc": "ms-settings:about",
    "restart": "ms-settings:windowsupdate",
    "roaming": "ms-settings:network-cellular",
    "sensing": "ms-settings:privacy",
    "snap": "ms-settings:multitasking",
    "swipe keyboard": "ms-settings:typing",
    "system sounds": "ms-settings:sound",
    "system volume": "ms-settings:sound",
    "temporary files": "ms-settings:storagesense",
    "three finger": "ms-settings:devices-touchpad",
    "three finger gesture": "ms-settings:devices-touchpad",
    "typing suggestions": "ms-settings:typing",
    "usb selective suspend": "ms-settings:usb",
    "virtual desktops": "ms-settings:multitasking",
    "virus threat": "ms-settings:windowsdefender",
    "wifi sense": "ms-settings:network-wifi",
    "work school": "ms-settings:workplace",
    "workplace": "ms-settings:workplace",
    "workplace account": "ms-settings:workplace",
    "volume": "ms-settings:sound",
    # Round14 exact pages (crazy358): network/display/
    # accessibility/audio/privacy/security/system/
    # accounts/language/dnd-submode/gaming/start
    # concepts had no landing; one exact page each,
    # and the same concept table drives state reads
    # and gated unsupported changes generally.
    "accessibility display": "ms-settings:easeofaccess-display",
    "account info access": "ms-settings:privacy-accountinfo",
    "account type": "ms-settings:yourinfo",
    "adaptive charging": "ms-settings:batterysaver",
    "admin account": "ms-settings:otherusers",
    "alarms and clock": "ms-settings:dateandtime",
    "alarms mode": "ms-settings:notifications",
    "antivirus": "ms-settings:windowsdefender",
    "app and browser control": "ms-settings:windowsdefender",
    "app archive": "ms-settings:appsfeatures",
    "app screen time": "ms-settings:batterysaver",
    "aspect ratio": "ms-settings:display",
    "audio codec": "ms-settings:sound",
    "audio devices": "ms-settings:sound",
    "automatic dnd": "ms-settings:notifications",
    "automatic sample submission": "ms-settings:windowsdefender",
    "automatic timezone": "ms-settings:dateandtime",
    "backup last": "ms-settings:backup",
    "battery cycle": "ms-settings:batterysaver",
    "battery cycle count": "ms-settings:batterysaver",
    "battery level": "ms-settings:batterysaver",
    "battery takke": "ms-settings:batterysaver",
    "battery temperature": "ms-settings:batterysaver",
    "bluetooth codec": "ms-settings:bluetooth",
    "bluetooth version": "ms-settings:bluetooth",
    "boot time": "ms-settings:about",
    "brightness and color": "ms-settings:display",
    "brightness level": "ms-settings:display",
    "brightness slider": "ms-settings:display",
    "broad file system access": "ms-settings:privacy-broadfilesystemaccess",
    "build number": "ms-settings:about",
    "calendar access": "ms-settings:privacy-calendar",
    "camera access": "ms-settings:privacy-webcam",
    "camera device": "ms-settings:camera",
    "camera permission": "ms-settings:privacy-webcam",
    "cellular signal": "ms-settings:network-cellular",
    "clock settings": "ms-settings:dateandtime",
    "color blindness filter": "ms-settings:easeofaccess-colorfilter",
    "color depth": "ms-settings:display-advanced",
    "computer name": "ms-settings:about",
    "console settings": "ms-settings:developers",
    "contacts access": "ms-settings:privacy-contacts",
    "cooling policy": "ms-settings:powersleep",
    "copilot button": "ms-settings:taskbar",
    "corner overflow": "ms-settings:taskbar",
    "cpu": "ms-settings:about",
    "cpu temperature": "ms-settings:about",
    "cpu usage": "ms-settings:about",
    "currency format": "ms-settings:regionlanguage",
    "cursor blink rate": "ms-settings:easeofaccess-textcursor",
    "cursor thickness": "ms-settings:easeofaccess-textcursor",
    "default graphics": "ms-settings:display-advancedgraphics",
    "default mic": "ms-settings:sound",
    "default pdf app": "ms-settings:defaultapps",
    "default save location": "ms-settings:storagesense",
    "default speaker": "ms-settings:sound",
    "defender version": "ms-settings:windowsdefender",
    "device pairing": "ms-settings:bluetooth",
    "device performance and health": "ms-settings:windowsdefender",
    "diagnostics feedback": "ms-settings:privacy-feedback",
    "dictation language": "ms-settings:speech",
    "digital license": "ms-settings:activation",
    "disk bharla": "ms-settings:storagesense",
    "disk space": "ms-settings:storagesense",
    "disk type": "ms-settings:storagesense",
    "display hz": "ms-settings:display-advanced",
    "display resolution": "ms-settings:display",
    "display scaling": "ms-settings:display",
    "dns server": "ms-settings:network",
    "double click speed": "ms-settings:mousetouchpad",
    "download speed": "ms-settings:network-status",
    "drive health": "ms-settings:storagesense",
    "email access": "ms-settings:privacy-email",
    "end task": "ms-settings:taskbar",
    "enhance pointer precision": "ms-settings:mousetouchpad",
    "environment variables": "ms-settings:about",
    "ethernet link": "ms-settings:network-ethernet",
    "external monitor": "ms-settings:display",
    "eye tracker access": "ms-settings:privacy-eyetracker",
    "fan speed": "ms-settings:about",
    "firewall and network protection": "ms-settings:windowsdefender",
    "firewall profile": "ms-settings:windowsdefender",
    "firmware settings": "ms-settings:recovery",
    "flash screen": "ms-settings:easeofaccess-audio",
    "focus session": "ms-settings:quiethours",
    "folder options": "ms-settings:storagesense",
    "font size": "ms-settings:fonts",
    "four finger swipe": "ms-settings:devices-touchpad",
    "free space": "ms-settings:storagesense",
    "game recordings": "ms-settings:gaming-gamedvr",
    "gaming mode": "ms-settings:gaming-gamemode",
    "gateway": "ms-settings:network-status",
    "gpu temperature": "ms-settings:display-advancedgraphics",
    "gpu usage": "ms-settings:display-advancedgraphics",
    "hello pin": "ms-settings:signinoptions",
    "hidden files": "ms-settings:storagesense",
    "hotspot devices": "ms-settings:network-mobilehotspot",
    "important notifications only": "ms-settings:notifications",
    "inactive scrolling": "ms-settings:mousetouchpad",
    "indexing options": "ms-settings:search",
    "inking and typing": "ms-settings:privacy-speechtyping",
    "insider build": "ms-settings:windowsinsider",
    "installed ram": "ms-settings:about",
    "ip address": "ms-settings:network-status",
    "ipv6 address": "ms-settings:network",
    "keyboard repeat rate": "ms-settings:typing",
    "landscape mode": "ms-settings:display",
    "last boot": "ms-settings:about",
    "last scan": "ms-settings:windowsdefender",
    "legacy components": "ms-settings:optionalfeatures",
    "link phone": "ms-settings:mobile-devices",
    "location access": "ms-settings:privacy-location",
    "location permission": "ms-settings:privacy-location",
    "mac address": "ms-settings:network-wifi",
    "make text bigger": "ms-settings:easeofaccess-display",
    "maximum processor state": "ms-settings:powersleep",
    "media features": "ms-settings:optionalfeatures",
    "messaging access": "ms-settings:privacy-messaging",
    "mic permission": "ms-settings:privacy-microphone",
    "microphone access": "ms-settings:privacy-microphone",
    "microphone properties": "ms-settings:sound",
    "microphone setup": "ms-settings:sound",
    "minimum processor state": "ms-settings:powersleep",
    "monitor size": "ms-settings:display",
    "network usage": "ms-settings:datausage",
    "news widget": "ms-settings:taskbar",
    "notification access": "ms-settings:notifications",
    "notification duration": "ms-settings:easeofaccess-visualeffects",
    "notification grouping": "ms-settings:notifications",
    "onedrive sync status": "ms-settings:backup",
    "other devices access": "ms-settings:privacy-otherdevices",
    "overflow icons": "ms-settings:taskbar",
    "page file": "ms-settings:about",
    "page file size": "ms-settings:about",
    "pair device": "ms-settings:bluetooth",
    "password protected sharing": "ms-settings:network-advancedsettings",
    "pci express power": "ms-settings:powersleep",
    "per app graphics": "ms-settings:display-advancedgraphics",
    "performance options": "ms-settings:about",
    "phone calls access": "ms-settings:privacy-phonecalls",
    "pinch zoom": "ms-settings:devices-touchpad",
    "ping": "ms-settings:network-status",
    "playback device": "ms-settings:sound",
    "pointer size": "ms-settings:easeofaccess-mousepointer",
    "portrait mode": "ms-settings:display",
    "power and battery": "ms-settings:powersleep",
    "printer ready": "ms-settings:printers",
    "priority mode": "ms-settings:notifications",
    "priority notifications only": "ms-settings:notifications",
    "privacy camera": "ms-settings:privacy-webcam",
    "processor": "ms-settings:about",
    "processor power": "ms-settings:powersleep",
    "processor security": "ms-settings:windowsdefender",
    "profile picture": "ms-settings:yourinfo",
    "projector": "ms-settings:project",
    "proxy address": "ms-settings:network-proxy",
    "proxy port": "ms-settings:network-proxy",
    "quick assist": "ms-settings:remotedesktop",
    "radios access": "ms-settings:privacy-radios",
    "ram usage": "ms-settings:about",
    "ram vapara": "ms-settings:about",
    "recently added apps": "ms-settings:personalization-start",
    "recommended apps": "ms-settings:personalization-start",
    "record game clips": "ms-settings:gaming-gamedvr",
    "recording device": "ms-settings:sound",
    "refresh hz": "ms-settings:display-advanced",
    "region format": "ms-settings:regionlanguage",
    "repeat callers": "ms-settings:notifications",
    "reputation protection": "ms-settings:windowsdefender",
    "restore point": "ms-settings:recovery",
    "restore points": "ms-settings:recovery",
    "scaling factor": "ms-settings:display",
    "scanner ready": "ms-settings:printers",
    "screen and sleep": "ms-settings:powersleep",
    "screen brightness": "ms-settings:display",
    "screen on time": "ms-settings:batterysaver",
    "screen resolution": "ms-settings:display",
    "screen size": "ms-settings:display",
    "scroll bars": "ms-settings:easeofaccess-visualeffects",
    "second display": "ms-settings:display",
    "secure boot": "ms-settings:windowsdefender",
    "show file extensions": "ms-settings:storagesense",
    "sleep button action": "ms-settings:powersleep",
    "smart status": "ms-settings:storagesense",
    "speaker setup": "ms-settings:sound",
    "starred contacts only": "ms-settings:notifications",
    "startup settings": "ms-settings:recovery",
    "startup sound": "ms-settings:sound",
    "storage rikama": "ms-settings:storagesense",
    "storage space": "ms-settings:storagesense",
    "sync settings": "ms-settings:sync",
    "system protection": "ms-settings:recovery",
    "system restore": "ms-settings:recovery",
    "system uptime": "ms-settings:about",
    "tasks access": "ms-settings:privacy-tasks",
    "text scaling": "ms-settings:easeofaccess-display",
    "three finger tap": "ms-settings:devices-touchpad",
    "time zone settings": "ms-settings:dateandtime",
    "toast notifications": "ms-settings:notifications",
    "touch keyboard button": "ms-settings:taskbar",
    "tpm": "ms-settings:windowsdefender",
    "tpm version": "ms-settings:windowsdefender",
    "uefi firmware": "ms-settings:recovery",
    "uninstall updates": "ms-settings:windowsupdate",
    "update check": "ms-settings:windowsupdate",
    "upload speed": "ms-settings:network-status",
    "usable ram": "ms-settings:about",
    "usb devices": "ms-settings:usb",
    "user account": "ms-settings:yourinfo",
    "virtual memory": "ms-settings:about",
    "virtual surround": "ms-settings:sound",
    "virus and threat protection": "ms-settings:windowsdefender",
    "volume level": "ms-settings:sound",
    "volume takke": "ms-settings:sound",
    "vpn ip": "ms-settings:network-vpn",
    "vpn server": "ms-settings:network-vpn",
    "wifi band": "ms-settings:network-wifi",
    "wifi channel": "ms-settings:network-wifi",
    "wifi generation": "ms-settings:network-wifi",
    "cloud delivered protection": "ms-settings:windowsdefender",
    "lid close action": "ms-settings:powersleep",
    "power button action": "ms-settings:powersleep",
    "wifi level": "ms-settings:network-wifi",
    "title bar": "ms-settings:personalization-colors",
    "mouse battery": "ms-settings:bluetooth",
    "keyboard battery": "ms-settings:bluetooth",
    "ssd": "ms-settings:storagesense",
    "hdd": "ms-settings:storagesense",
    "multiple monitors": "ms-settings:display",
    "news and interests": "ms-settings:taskbar",
    "hearing aids": "ms-settings:easeofaccess-hearing",
    "inactive window scrolling": "ms-settings:mousetouchpad",
    "documents library": "ms-settings:storagesense",
    "videos library": "ms-settings:storagesense",
    "new content save": "ms-settings:storagesense",
    "turn windows features on or off": "ms-settings:optionalfeatures",
    "windows subsystem for linux": "ms-settings:developers",
    "taskbar end task": "ms-settings:taskbar",
    "file explorer settings": "ms-settings:storagesense",
    "show hidden files": "ms-settings:storagesense",
    "file extensions": "ms-settings:storagesense",
    "default terminal app": "ms-settings:defaultapps",
    "windows terminal settings": "ms-settings:defaultapps",
    "powershell settings": "ms-settings:defaultapps",
    "command prompt settings": "ms-settings:defaultapps",
    "clipboard sync across devices": "ms-settings:clipboard",
    "alarms only mode": "ms-settings:notifications",
    "priority only mode": "ms-settings:notifications",
    "focus assist rules": "ms-settings:quiethours",
    "microphone recording gaming": "ms-settings:gaming-gamebar",
    "mouse settings gaming": "ms-settings:mousetouchpad",
    "keyboard settings gaming": "ms-settings:typing",
    "hardware gpu scheduling": "ms-settings:display-advancedgraphics",
    "privacy microphone": "ms-settings:privacy-microphone",
    "privacy location": "ms-settings:privacy-location",
    "privacy contacts": "ms-settings:privacy-contacts",
    "privacy calendar": "ms-settings:privacy-calendar",
    "privacy email": "ms-settings:privacy-email",
    "privacy messaging": "ms-settings:privacy-messaging",
    "privacy phone calls": "ms-settings:privacy-phonecalls",
    "privacy tasks": "ms-settings:privacy-tasks",
    "privacy videos": "ms-settings:privacy-videos",
    "privacy music": "ms-settings:privacy-musiclibrary",
    "privacy file system": "ms-settings:privacy-broadfilesystemaccess",
    "privacy background apps": "ms-settings:privacy-backgroundapps",
    "privacy app diagnostics": "ms-settings:privacy-appdiagnostics",
    "privacy automatic downloads": "ms-settings:privacy-automaticfiledownloads",
    "privacy activity history": "ms-settings:privacy-activityhistory",
    "privacy account info": "ms-settings:privacy-accountinfo",
    "privacy voice activation": "ms-settings:privacy-voiceactivation",
    "privacy eye tracker": "ms-settings:privacy-eyetracker",
    "privacy other devices": "ms-settings:privacy-otherdevices",
    "privacy radios": "ms-settings:privacy-radios",
    "privacy speech": "ms-settings:privacy-speech",
    "privacy inking": "ms-settings:privacy-speechtyping",
    "privacy feedback": "ms-settings:privacy-feedback",
    "inking privacy": "ms-settings:privacy-speechtyping",
    "battery recommendations": "ms-settings:batterysaver",
    "sleep button": "ms-settings:powersleep",
    "usb selective suspend settings": "ms-settings:usb",
    "automatic battery saver": "ms-settings:batterysaver",
    "display brightness settings": "ms-settings:display",
    "animation settings": "ms-settings:easeofaccess-visualeffects",
    "audio devices settings": "ms-settings:sound",
    "add bluetooth device": "ms-settings:bluetooth",
    "device pairing settings": "ms-settings:bluetooth",
    "mobile device settings": "ms-settings:mobile-devices",
    "title bar settings": "ms-settings:personalization-colors",
    "narrator commands": "ms-settings:easeofaccess-narrator",
    "magnifier commands": "ms-settings:easeofaccess-magnifier",
    "accessibility shortcuts": "ms-settings:easeofaccess",
    "keyboard shortcuts accessibility": "ms-settings:easeofaccess-keyboard",
    "flash notifications": "ms-settings:easeofaccess-audio",
    "captions color": "ms-settings:easeofaccess-closedcaptioning",
    "voice typing language": "ms-settings:speech",
    "dictation microphone": "ms-settings:speech",
    "tts voices": "ms-settings:speech",
    "default voice": "ms-settings:speech",
    "magnifier follow keyboard": "ms-settings:easeofaccess-magnifier",
    "magnifier follow text cursor": "ms-settings:easeofaccess-magnifier",
    "voice access microphone": "ms-settings:easeofaccess-voiceaccess",
    "voice access commands list": "ms-settings:easeofaccess-voiceaccess",
    "wifi protocol": "ms-settings:network-wifi",
    "wifi signal": "ms-settings:network-wifi",
    "windows edition": "ms-settings:about",
    "windows ink workspace": "ms-settings:pen",
    "windows license": "ms-settings:activation",
    "windows startup sound": "ms-settings:sound",
    "windows version": "ms-settings:about",
    "workgroup": "ms-settings:about",
}

# Bare ambiguous page nouns (crazy163): "phone"/"pen"/
# "family"/"sync" bare are apps/verbs, never their Settings
# page; the word "settings" is what lands those pages.
_BARE_AMBIGUOUS_PAGES = (
    # Round13 (crazy340): bare calendar/maps/face/
    # hello/energy/delivery/restart/preview/snap/
    # sensing/project/roaming/cleanup are apps,
    # verbs or topics, never their Settings page.
    "calendar", "maps", "face", "hello", "energy",
    "delivery", "restart", "preview", "snap",
    "sensing", "project", "roaming", "cleanup",
    "dialup", "encryption", "hearing", "iris",
    "camera", "notifications", "notification", "search",
    "start", "apps", "update", "time", "date", "language",
    "power", "about", "pen", "focus", "speech", "proxy",
    "vpn", "ethernet", "magnifier", "narrator", "family",
    "sync", "multitasking", "projecting", "phone", "tablet",
    "colors", "color", "background", "wallpaper", "cellular",
    "usb", "autoplay", "typing", "devices", "captions",
    "airplane", "sign in", "sign-in",
    # Round5 (crazy179): bare sleep/security/feedback/audio
    # are verbs/apps/topics, never their Settings page.
    "sleep", "security", "defender", "firewall",
    "permissions", "permission", "diagnostics", "feedback",
    "developer", "audio", "speaker",
    # Round7 (crazy215): bare screen/bhasha/vel/tarikh/dns/
    # ip/hibernate/dictation/graphics/monitor/captures are
    # topics, verbs or apps, never their Settings page.
    "screen", "bhasha", "vel", "tarikh", "dns", "ip",
    "hibernate", "dictation", "graphics", "monitor",
    "captures", "scaling", "resolution", "inking",
    "dark mode",
    # Round8 (crazy235): bare password/pin/fingerprint/
    # hdr/lid/sim/touch/contrast/subtitles/webcam/emoji/
    # clock/timezone/scanners/trackpad/scroll/cursor/
    # pointer/disk/drive/programs/system are topics,
    # secrets or apps, never their Settings page.
    "password", "pin", "fingerprint", "hdr", "lid", "sim",
    "touch", "contrast", "subtitles", "webcam", "emoji",
    "suggestions", "recommendations", "advertising",
    "clock", "timezone", "time zone", "scanners",
    "trackpad", "scroll", "cursor", "pointer", "disk",
    "drive", "programs", "system", "casting", "protocol",
    # Round9 (crazy251): bare scan/wheel/gestures/
    # currency/headphones/kiosk/rotation/spotlight/
    # widgets/copilot/recall/mono/timeline/quick/remote
    # are topics or apps, never their Settings page.
    "scan", "wheel", "gestures", "handwriting",
    "currency", "headphones", "earbuds", "loudness",
    "kiosk", "rotation", "orientation", "landscape",
    "portrait", "spotlight", "accent", "transparency",
    "animations", "widgets", "weather", "news",
    "copilot", "recall", "mono", "timeline", "overflow",
    "indexing", "charging", "quick", "remote",
    "quarantine", "xbox", "recordings", "slideshow")


def canonical_app(name: str) -> Optional[Tuple[str, str, str]]:
    """Resolve a spoken app/folder/settings name to a launchable
    target, or None when it is not a single app at all (a compound
    command the planner must decompose, never a shell target)."""
    if not isinstance(name, str) or len(name) > 200:
        return None
    import unicodedata as _ud
    name = "".join(
        c for c in _ud.normalize("NFKC", name)
        if _ud.category(c) != "Cf")
    text = " ".join(name.strip().lower().split())
    text = text.rstrip(".!?")
    for suffix in (" for me", " please", " app", " application"):
        if text.endswith(suffix):
            text = text[: -len(suffix)].strip()
    for prefix in ("the ", "my ", "a ", "an "):
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
    if not text or "," in text or " and " in text \
            or " then " in text:
        return None
    if text in APP_ALIASES:
        return APP_ALIASES[text]
    # Exact Settings-page identity beats typo correction
    # (crazy136): "taskbar" near-miss-corrected to Task
    # Manager, a different surface entirely.
    _page0 = " ".join(
        text.replace("settings", "").replace("page", "").split())
    if _page0 in _SETTINGS_PAGES and (
            "settings" in text or text == _page0 and _page0
            not in _BARE_AMBIGUOUS_PAGES):
        return (_SETTINGS_PAGES[_page0], "Settings",
                "system_control")
    # A unique typo of a known app corrects to that app; a typo
    # of a site falls through to the site/planner lane.  The
    # misspelling itself is never a shell target.
    from friday.windows.app_launch import (
        display_name, near_miss_app)
    corrected = near_miss_app(text, extra=(
        "gmail", "youtube", "instagram", "facebook", "maps",
        "inbox", "email"))
    if corrected is not None:
        if corrected in APP_ALIASES:
            return APP_ALIASES[corrected]
        if isinstance(corrected, str) and len(corrected) <= 64 \
                and corrected[:1].isalnum() \
                and ".." not in corrected \
                and all(ch.isalnum() or ch in "._+-"
                        for ch in corrected) \
                and corrected not in (
                    "gmail", "youtube", "instagram", "facebook",
                    "maps", "inbox", "email"):
            display = display_name(corrected)
            return corrected, (str(display)[:100]
                               if isinstance(display, str)
                               and display else corrected), \
                "system_control"
        return None
    # "settings display page" / "display settings" -> known page.
    page = text.replace("settings", "").replace("page", "")
    page = " ".join(page.split())
    if page in _SETTINGS_PAGES and (
            "settings" in text or text == page and page
            not in _BARE_AMBIGUOUS_PAGES):
        return (_SETTINGS_PAGES[page], "Settings",
                "system_control")
    if " " not in text and len(text) <= 64 \
            and not text.isdigit() \
            and text[0].isalnum() and ".." not in text \
            and all(ch.isalnum() or ch in "._+-" for ch in text):
        # A single-token installed-app id; the shell resolves it or
        # refuses honestly. Leading -/. tokens are flags/paths,
        # never app ids handed to the shell.
        return text, text, "system_control"
    return None

# routine -> (toggle, steps-builder)
def steps_for(routine: str, args: Dict[str, Any],
              preferred_apps=None
              ) -> Optional[Tuple[str, List[RoutineStep]]]:
    if not isinstance(args, dict):
        return None
    _q = args.get("query")
    if "query" in args and _q is not None \
            and not isinstance(_q, str):
        return None  # corrupt query is not an empty query
    if isinstance(_q, str) and len(_q) > 2000:
        return None  # never silently search a truncated query
    query = _q.strip() if isinstance(_q, str) else ""
    if routine == "open_gmail":
        return "email", [RoutineStep(
            "open", "https://mail.google.com", expect="Inbox")]
    if routine == "open_maps":
        url = "https://maps.google.com"
        if query:
            url += "/maps/search/" + quote_plus(query)
        return "browser", [RoutineStep("open", url, expect="Maps")]
    if routine == "open_youtube":
        url = "https://www.youtube.com"
        if query:
            url = ("https://www.youtube.com/results?search_query="
                   + quote_plus(query))
        return "browser", [RoutineStep("open", url, expect="YouTube")]
    if routine == "open_app":
        _app = args.get("app")
        app = _app.strip() if isinstance(_app, str) else ""
        if not app or len(app) > 500 or " and " in app.lower() \
                or app.isdigit() or __import__("re").search(
                    r"\b(?:do[- ]?not|don'?t|dont|never)\b",
                    app.lower()):
            return None  # numeric token is an IP encoding /
            # number, never an app launch target
        if " " not in app and "." in app and "/" not in app \
                and not app.endswith("++"):
            # Bare host only: userinfo/port/query tricks
            # ("example.com@evil.example") are not a site the
            # user named.
            import re as _re
            if not _re.fullmatch(
                    r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
                    r"(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+",
                    app.lower()):
                return None
            _host = app.lower()
            # Numeric/hex IP encodings browsers resolve as
            # loopback/private (0x7f.0.0.1, 0177.0.0.1) are
            # not public sites the user named.
            if all(part.isdigit() or part.startswith("0x")
                   for part in _host.split(".")):
                return None
            if _host == "localhost" or _host.endswith(
                    (".localhost", ".local", ".internal")):
                return None
            try:
                import ipaddress as _ip
                _addr = _ip.ip_address(_host)
            except ValueError:
                _addr = None
            if _addr is not None and not _addr.is_global:
                return None  # loopback/private host is not a site
            return "browser", [RoutineStep("open", "https://" + app),
                               RoutineStep("read")]
        # Compound names are the planner's, never a shell target.
        if "," in app or " then " in app.lower():
            return None
        # Deterministic desktop routine carries the canonical app
        # name, folder handling and a window expectation
        # (Calculator, File Explorer, Downloads...).
        from friday.human.desktop_routines import \
            match_desktop_command
        plan = match_desktop_command(
            "open " + app, preferred_apps=preferred_apps)
        if plan is not None:
            return plan.toggle, plan.steps
        # Spoken names the desktop matcher does not own (settings
        # pages, WhatsApp, VS Code...) resolve to launch ids.
        resolved = canonical_app(app)
        if resolved is None:
            return None  # compound goal: planner decomposes it
        launch, expect, toggle = resolved
        return toggle, [RoutineStep("open", launch, expect=expect)]
    if routine == "media_control":
        _action = args.get("action")
        action = _action.strip().lower()[:32] \
            if isinstance(_action, str) else ""
        action = {"resume": "play", "skip": "next"}.get(
            action, action)
        if action in ("seek_back", "seek_forward"):
            _secs = args.get("seconds", args.get("value"))
            if isinstance(_secs, bool):
                return None
            if isinstance(_secs, int) and not 0 < _secs <= 3600:
                return None
            secs = str(_secs).strip() if isinstance(
                _secs, (int, str)) else ""
            if len(secs) > 4 or not secs.isascii() \
                    or not secs.isdigit() \
                    or not 0 < int(secs) <= 3600:
                return None
            return "system_control", [RoutineStep(
                "media", action, text=secs, expect="position")]
        if action == "set_speed":
            _rate = args.get("value", args.get("rate"))
            if isinstance(_rate, bool) or not isinstance(
                    _rate, (int, float, str)):
                return None
            try:
                rate = float(str(_rate).strip().rstrip("x"))
            except ValueError:
                return None
            if not 0.25 <= rate <= 4.0:
                return None
            text = "%g" % rate
            return "system_control", [RoutineStep(
                "media", action, text=text,
                expect=f"speed {text}x")]
        if action in ("speed_up", "speed_down", "loop_one",
                      "loop_all", "loop_off", "shuffle_on",
                      "shuffle_off", "download",
                      "chapter_next", "chapter_previous"):
            expect = {
                "loop_one": "repeat one",
                "loop_all": "repeat all",
                "loop_off": "repeat off",
                "shuffle_on": "shuffle on",
                "shuffle_off": "shuffle off",
                "download": "downloaded",
            }.get(action, "speed" if "speed" in action
                  else "chapter")
            return "system_control", [RoutineStep(
                "media", action, expect=expect)]
        if action not in ("play", "pause", "next", "previous"):
            return None
        expect = {"pause": "paused", "play": "playing"}.get(
            action, "")
        return "system_control", [RoutineStep(
            "media", action, expect=expect)]
    if routine == "volume":
        _action = args.get("action")
        action = _action.strip().lower()[:32] \
            if isinstance(_action, str) else ""
        if action == "set":
            _value = args.get("value")
            if isinstance(_value, bool):
                return None
            if isinstance(_value, int) and not 0 <= _value <= 100:
                return None
            value = str(_value).strip() if isinstance(
                _value, (int, str)) else ""
            if len(value) > 3 or not value.isascii() \
                    or not value.isdigit() or int(value) > 100:
                return None
            return "system_control", [RoutineStep(
                "volume", "set", text=str(int(value)),
                expect="volume")]
        if action not in ("mute", "unmute", "up", "down"):
            return None
        return "system_control", [RoutineStep(
            "volume", action,
            text="10" if action in ("up", "down") else "",
            expect="volume")]
    if routine == "web_search":
        if not query:
            return None
        return "browser", [RoutineStep(
            "open",
            "https://www.google.com/search?q=" + quote_plus(query),
            expect=query.split()[0])]
    if routine == "screenshot":
        return "system_control", [RoutineStep("screenshot")]
    if routine == "lock_screen":
        # Real step: Win+L on Windows; surface key action verifies
        # by layout change. Off-surface this falls through.
        return "system_control", [RoutineStep("key", "win+l")]
    return None  # tell_time / tell_date are handlers, not steps


def handler_for(routine: str, *, now: Optional[float] = None
                ) -> Optional[str]:
    if routine not in ("tell_time", "tell_date"):
        return None
    if now is None:
        now = time.time()
    # now=0 is a real epoch, not "use wall clock"; NaN/inf/
    # bool/string raise instead of fabricating a time.
    import math
    if isinstance(now, bool) or not isinstance(now, (int, float)) \
            or not -62135596800 <= now <= 253402300799 \
            or not math.isfinite(float(now)):
        raise ValueError("invalid timestamp")
    dt = datetime.fromtimestamp(now)
    if routine == "tell_time":
        return dt.strftime("It's %I:%M %p.")
    if routine == "tell_date":
        return dt.strftime("Today is %A, %d %B %Y.")
    return None


ALL_ROUTINES = ("open_gmail", "open_maps", "open_youtube",
                "open_app", "web_search", "tell_time", "tell_date",
                "screenshot", "lock_screen", "media_control",
                "volume")


def lock_screen_now(platform: Optional[str] = None) -> dict:
    """Direct lock via Win32; honest failure off Windows."""
    if platform is not None and (
            not isinstance(platform, str) or not platform.strip()
            or len(platform) > 32):
        # Corrupt platform must not fall back to the real
        # platform and lock a screen nobody asked to lock.
        return {"ok": False, "detail": "invalid platform"}
    plat = platform if isinstance(platform, str) else sys.platform
    if plat != "win32":
        return {"ok": False,
                "detail": "lock needs Windows"}
    import ctypes
    ok = bool(ctypes.windll.user32.LockWorkStation())
    return {"ok": ok,
            "detail": "LockWorkStation called" if ok
            else "LockWorkStation refused"}
