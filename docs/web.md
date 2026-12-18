# Web app

Type a title, pick the right one from the posters, choose audio and subtitle languages if you care, and press **Look what is out there**. The ⚙ at the top right holds the countries, the streaming services and the ranking; your browser remembers them.

## Run it

```sh
docker build -t wiot .
docker run -d --name wiot --env-file .env -p 127.0.0.1:8000:8000 -v wiot-cache:/cache --restart unless-stopped wiot
```

Open http://localhost:8000.

After changing the code, rebuild and replace the container:

```sh
docker build -t wiot . && docker rm -f wiot
```

Then run the same `docker run` again.

Without Docker:

```sh
uv run --extra web wiot-web      # http://127.0.0.1:8000
```

## On your phone

Publish the port to your network instead of only this machine: `-p 8000:8000` instead of `-p 127.0.0.1:8000:8000`. Then open `http://<your PC's address>:8000` on a phone on the same Wi-Fi.

On Windows with Docker inside WSL 2, Windows has to forward the port to WSL first. In PowerShell as administrator:

```powershell
netsh interface portproxy add v4tov4 listenport=8000 listenaddress=0.0.0.0 connectport=8000 connectaddress=<WSL address>
New-NetFirewallRule -DisplayName wiot -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -RemoteAddress LocalSubnet
```

The WSL address comes from `ip -4 addr show eth0` in WSL and can change after a reboot. To undo it:

```powershell
netsh interface portproxy delete v4tov4 listenport=8000 listenaddress=0.0.0.0
Remove-NetFirewallRule -DisplayName wiot
```

## Notes

- The keys come from `.env` and stay on the server; the image doesn't contain them.
- The cache lives in the `wiot-cache` volume, so a restart costs no requests.
- The app does nothing in the background. Docker checks `/healthz` every 30 seconds, which calls no API.
- Anyone who can open the page can use your monthly requests. To ask for a password, set `WIOT_PASSWORD` in `.env` (any user name works).
