# Pak Maweshi: setup (GitHub -> Cloudflare Pages, phone server through a tunnel, pictures in Appwrite)

How it fits together
- Website (index.html, with the admin panel inside "More"): GitHub repo -> Cloudflare Pages.
- Server (maweshi_server.py): runs on your phone in Termux. Saves users, ads, premium, banners in maweshi.db.
- Tunnel: Cloudflare quick tunnel from the phone. start.sh publishes the new address to backend.json in the GitHub repo; the website reads it, so a changed address needs no editing.
- Pictures: sent by the server to your Appwrite bucket. The Appwrite key stays on the phone only.
- Admin: the panel appears only after signing in as drrafiullahtajazai@gmail.com. The server checks this too. Nobody can sign up with that email; its password is set in server_config.json.

## 1. Appwrite (use the SAME project and bucket as the store, no new project)
1. Console -> your existing project -> Overview -> API keys -> create a key (or reuse the store's) with scopes: files.read, files.write. Copy the key.
2. Note: Project ID, Bucket ID (Storage -> your bucket -> Settings), and the endpoint (e.g. https://cloud.appwrite.io/v1, or the regional one shown in the console).
3. In the bucket settings make sure file size allows 2 MB and JPEG/PNG/WebP are allowed.
Path in the bucket: Appwrite buckets have no folders, so every Maweshi picture gets a file ID starting with `pm_`. Store files stay separate by that prefix, and the server only deletes `pm_` files.

## 2. Phone (Termux)
Put these files in `~/Pak-maweshi-main/Pak-maweshi-main/` (your current folder): maweshi_server.py, publish_url.py, start.sh, stop.sh, server_config.example.json
```
cd ~/Pak-maweshi-main/Pak-maweshi-main
cp server_config.example.json server_config.json
nano server_config.json      # fill: admin_password, smtp (Gmail app password), appwrite (4 values), github repo + token
chmod +x start.sh stop.sh
pkg install python cloudflared   # skip what is already installed
./start.sh
```
Leave it running (use `termux-wake-lock`, and run `./start.sh &` or in a second Termux session). It restarts the server and tunnel if they stop, and republishes the address each time. `./stop.sh` stops only Maweshi (it does not touch the store or Car Mechanic servers).
Check: `curl http://127.0.0.1:8791/api/ping` should show {"ok": true, "appwrite": true}.
The GitHub token: fine-grained token, only the Pak-maweshi repo, permission "Contents: read and write". server_config.json is in .gitignore, never upload it.

## 3. GitHub and Cloudflare Pages
1. Upload to the repo (replace old files): index.html, config.js, robots.txt, .gitignore, README.md, STEPS.md. Delete admin.html and supabase-setup.sql. Do NOT upload server_config.json.
2. config.js -> backendFile must match your repo: https://raw.githubusercontent.com/OWNER/REPO/main/backend.json (now set to Rafiullah-1980/Pak-maweshi; change if your repo name differs, and set "repo" in server_config.json the same way).
3. Cloudflare -> Workers & Pages -> Create -> Pages -> connect the GitHub repo. Build command: none. Output directory: / (root). Deploy.
4. Open the Pages address, sign in as the admin email. "More" now shows the admin section (premium, banners, password reset).

## Daily use
- Give premium: More -> Admin -> user's email -> months.
- Forgot password: user taps the link, WhatsApp opens to you; use "Change a user's password" in the admin section.
- If the site says it cannot reach the server: check Termux is running start.sh; the site retries by reading the newest address from GitHub (it can lag a few minutes).

## Changed from the old version
- Supabase removed completely. admin.html merged into index.html.
- Fixed a bug: the sell form price box and the banner slider both had id "sp", so price could not be read when posting. Slider is now "spn".
- Email verification: signup now sends a 6-digit code from marwatstore.noreply@gmail.com; the account works only after the code is entered. Free users: 5 ads per 24 h, premium 20.
- Forgot password: a code is emailed and the user sets a new password on the site (no WhatsApp needed). The admin reset in More -> Admin still works.
- Limits: 5 signups/hour per IP, 60 s between codes, 5 wrong code tries, codes expire after 15 minutes. Accounts that existed before this update stay verified.

## Email verification (Gmail marwatstore.noreply@gmail.com)
1. Google Account of marwatstore.noreply@gmail.com -> Security -> turn on 2-Step Verification.
2. Security -> App passwords -> create one (name: pak-maweshi). Copy the 16 letters.
3. Put it in server_config.json under "smtp" -> "password" (spaces do not matter). Keep host smtp.gmail.com, port 465.
4. Restart: ./stop.sh && ./start.sh. Sign up with another email: the code mail arrives in a few seconds (check Spam the first time).
If "smtp" is empty the server refuses new signups with "email_not_configured". Gmail allows roughly 500 mails a day (check Google's current limit).
The app password lives only in server_config.json on the phone; it is in .gitignore and must never be uploaded.

## Pushing to GitHub from Termux
One time:
```
pkg update && pkg install git python -y
cd ~/Pak-maweshi-main/Pak-maweshi-main      # the folder that holds these files
nano server_config.json                      # github.repo = Rafiullah-1980/Pak-maweshi, github.token = your token
chmod +x push.sh
```
Token: GitHub -> Settings -> Developer settings -> Fine-grained tokens -> only the Pak-maweshi repository -> Contents: Read and write -> short expiry. Never paste it in chats.
Every time you change files:
```
./push.sh "short note about the change"
```
push.sh adds the files, refuses to push server_config.json / maweshi.db / uploads, pulls the phone-written backend.json first, then pushes. If it says "rejected" or shows a conflict, run it again; if still stuck, send the message here.
