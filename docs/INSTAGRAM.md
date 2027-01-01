# Stories on Instagram

Photos, carousels and reels need nothing but your sign-in: Castwerk uses the website like you do. The website cannot post a
story from a computer, so stories go through Meta's official interface, the “Instagram API with Instagram Login”. It is free.
You need:

* a **professional account** on Instagram (creator or business). You can switch in the app, and back, whenever you like.
* an **access token** from a Meta app of your own. As long as it only posts to your own accounts, Meta does not have to review the app,
  and you need no Facebook Page.
* an **address where Instagram can fetch the file**. Meta takes no upload from a computer here, it comes and gets the file.

Until January 2027 Castwerk used the unofficial library instagrapi instead, which behaves like a phone. After that Meta signed a
user out of every device and asked for new passwords. So it is gone, and with it what only the app can do:
**link stickers, polls and highlights**. Meta's interface does not offer them.

## 1. The access token

Meta changes the names of its menus now and then. As of January 2027:

1. Open <https://developers.facebook.com/apps>, sign in and press **Create app**. Choose **Other**, then the type **Business**. Any name will do.
2. In the app, find the product **Instagram** and press **Set up**. Open **API setup with Instagram login**.
3. Under **Generate access tokens**, add your Instagram account and sign in with it. If Meta says that the account has no role in the app, add
   it under **App roles, Roles** as an Instagram tester first, and accept the invitation in the settings of Instagram (Apps and websites).
4. Press **Generate token** next to the account and copy the token right away.
5. In Castwerk: **Accounts**, **Settings** of your Instagram account, **Access token for stories**, paste, **Save**. Castwerk asks Meta whom
   the token belongs to and shows the name on the account. Make sure it is the right one: the token decides where a story goes.

Every account needs a token of its own, but one app is enough for all of them. The app can stay in development mode.

A token lasts for 60 days. Castwerk renews it every week, so it only runs out when Castwerk is switched off for two months. It
can end when you change your password or remove the app in the settings of Instagram. Then the account says so, and you make a new one.

## 2. The address for the file

Castwerk itself should stay in your network. Therefore the files have a small server of their own, on port **8421**. It knows nothing but the
file that is being posted right now, under an address with 43 random characters, and forgets it as soon as the story is out. Every other
request gets a 404. It has no sign-in, no list of files, and no way to the rest of Castwerk.

This port, and only this one, has to be reachable from the internet through **HTTPS**:

* **Nginx Proxy Manager:** a new proxy host, for example `files.example.org`, scheme `http`, the address of Castwerk, port `8421`, with a
  certificate. Its access list has to be **Publicly accessible**, or Instagram is turned away as well.
* **Caddy:** `files.example.org { reverse_proxy 127.0.0.1:8421 }`
* **Without an open port at home:** a tunnel to port 8421, for example Cloudflare Tunnel or Tailscale Funnel.

Then tell Castwerk the address, in the file `.env` or in the settings of your stack, and start it again:

```bash
CASTWERK_FILES_URL=https://files.example.org
```

When the proxy runs on another computer than Castwerk, `CASTWERK_BIND` has to let it in, see “Open it from other devices” in the README.

## 3. Try it

Make a story, save it as a draft and press **Rehearse**. Instagram then really fetches the file and processes it, but nothing is published and
nobody sees anything of it. If that passes, the token, the address and the file are right.

| Castwerk says | What to do |
|---|---|
| Instagram could not fetch the file from Castwerk | Open your address with the phone, **without** Wi-Fi. An empty page (404) is right. A password, a 403 or no answer is not. |
| the access token for stories is not valid any more | Make a new one, steps 3 to 5 above. |
| this access token may not post stories | The token lacks the right `instagram_business_content_publish`. Make a new one and agree to everything Meta asks for. |
| Instagram blocks stories for now | Open Instagram on your phone and see whether it tells you something. Wait a day. |

## What Meta allows

* One photo (JPEG, up to 8 MB) or one video (3 to 60 seconds, up to 100 MB) per story. Castwerk converts your files.
* 50 to 100 posts in 24 hours, Meta's own pages do not agree. Castwerk stops long before that.
* Sources, read on 1 January 2027: [content publishing](https://developers.facebook.com/docs/instagram-platform/content-publishing),
  [Instagram Login](https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login),
  [access levels](https://developers.facebook.com/docs/instagram-platform/app-review),
  [renewing a token](https://developers.facebook.com/docs/instagram-platform/reference/refresh_access_token).
