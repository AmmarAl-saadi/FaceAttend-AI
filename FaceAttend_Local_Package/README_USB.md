# How to assemble the FaceAttend Offline USB Package

Follow these exact steps to prepare the USB drive for the client.

## 1. Download Portable Dependencies

You need to place these in the `bundled/` folder:

1. **Python**: Download [Python 3.11 Windows embeddable package (64-bit)](https://www.python.org/ftp/python/3.11.8/python-3.11.8-embed-amd64.zip)
   - Extract into `bundled/python-3.11-embed/`
2. **PHP**: Download [PHP 8.2 (Non Thread Safe) Windows zip](https://windows.php.net/downloads/releases/php-8.2.16-nts-Win32-vs16-x64.zip)
   - Extract into `bundled/php-8.2/`
3. **Node.js**: Download [Node.js 20 LTS Windows zip (64-bit)](https://nodejs.org/dist/v20.11.1/node-v20.11.1-win-x64.zip)
   - Extract into `bundled/node-20/`
4. **InsightFace Models**: Place the Buffalo_L model in `bundled/models/`
   - Path should be `bundled/models/buffalo_l/`

## 2. Prepare Offline PIP Packages

Inside the agent folder, on a PC with internet:
```
cd agent
pip download -r requirements.txt -d ../bundled/pip-packages/
```

## 3. Prepare Offline NPM Packages

Since the Next.js frontend is fully built and tested, you will simply copy the entire `FaceAttend_Local_Package` to the USB after you run `npm install` and `npm run build` once locally. You don't need an offline npm cache if you ship the `node_modules` folder inside the `frontend` directory on the USB.

## 4. Copy to USB

1. Format the USB to **exFAT** or **NTFS**.
2. Copy the contents of `FaceAttend_Local_Package` directly to the root of the USB drive (or inside a folder like `FaceAttend`).

## 5. Client Installation

1. Go to the client's PC.
2. Plug in the USB.
3. Drag the `FaceAttend_Local_Package` folder onto their Desktop (or `C:\`).
4. Run `INSTALL.bat` as Administrator.
5. Enter the master license key: `Ammar2002$$`
6. Wait for the silent install.
7. Open `http://localhost:3000` in their browser and log in.
