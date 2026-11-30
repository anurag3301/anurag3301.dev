# Setup the project on VPS
```sh
# clone the repo
git clone https://github.com/anurag3301/anurag3301.dev.git

cd anurag3301.dev

# Install deps
sudo apt install python3-pip 
pip install -r requirements.txt --break-system-packages

# setup Caddy for reverse proxy and https
sudo apt install -y debian-keyring debian-archive-keyring apt-transport-https curl
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt update
sudo apt install caddy
sudo sh -c 'cat > /etc/caddy/Caddyfile <<EOF
anurag3301.dev, www.anurag3301.dev {
    reverse_proxy 127.0.0.1:5000
}
EOF'
sudo systemctl restart caddy

# run `sudo visudo` and add following, replace the username if its something else
anurag ALL=NOPASSWD: /bin/systemctl status webserver
anurag ALL=NOPASSWD: /bin/systemctl restart webserver

# setup init script for the server
sudo sh -c "cat > /etc/systemd/system/webserver.service <<EOF
[Unit]
Description=anurag3301.dev webserver
After=network.target

[Service]
User=$(id -nu 1000)
Group=$(id -ng 1000)
WorkingDirectory=$(pwd)
ExecStart=$(eval echo ~$(id -nu 1000))/.local/bin/gunicorn -w 4 -b 127.0.0.1:5000 app:app
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF"

sudo systemctl daemon-reload
sudo systemctl enable webserver
sudo systemctl start webserver
```

# /learn: the video course
`learn/` is a Flask blueprint that serves the Progressive Learning course at
https://anurag3301.dev/learn/. Videos, plan and page code come from the
[progressive-learning](https://github.com/anurag3301/progressive-learning) checkout on the
VPS (kept current by its nightly pipeline); this repo only serves them.

| variable | default | meaning |
|---|---|---|
| `LEARN_ROOT` | `~/progressive-learning` | course checkout (videos in `<topic>/*.mp4`) |
| `LEARN_WEB` | `$LEARN_ROOT/course/web` | page files |
| `LEARN_DATA` | `~/.local/share/anurag3301-learn` | `key` file and `progress.json` |
| `LEARN_KEY` | (unset) | key, instead of the `key` file |

Watching needs no key. With the key (entered on the page, kept in an HttpOnly cookie)
progress is stored on the server; without it the page keeps progress in localStorage.

```sh
# create the key once on the VPS (read it back with: cat ~/.local/share/anurag3301-learn/key)
mkdir -p ~/.local/share/anurag3301-learn && umask 077 && \
  python3 -c "import secrets; print(secrets.token_urlsafe(24))" > ~/.local/share/anurag3301-learn/key
```

Video streams hold a request open, so gunicorn runs threaded workers
(`--worker-class gthread --workers 3 --threads 8`) in `webserver.service`.

# Checks and deploy
`.github/workflows/deploy.yml` ("Checks") runs on every push and pull request: compile
all Python, check the shell scripts parse, `pytest` (tests/), and build both Zola sites
with zola 0.22.1. Locally: `pip install pytest && python -m pytest -q`.

Deploys are pull-based (GitHub's runners cannot reach this VPS over SSH): the systemd
user timer `website-autodeploy.timer` runs `deploy/autodeploy.sh` every 2 minutes. When
`origin/master` has moved and the `checks` job passed for exactly that commit, it runs
`build.sh`. A commit whose checks or build fail is skipped until master moves again.

```sh
# install once on the VPS (user lingering must be on: sudo loginctl enable-linger $USER)
cp deploy/website-autodeploy.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now website-autodeploy.timer
journalctl --user -u website-autodeploy -f     # watch deploys
```
