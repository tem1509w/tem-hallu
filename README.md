# Tem Hallu

Tem Hallu là bot nhạc cho Discord, viết bằng Python. Bot lấy audio từ YouTube và các nguồn `yt-dlp` hỗ trợ; Spotify được dùng để tìm bài và lấy metadata, không phát audio trực tiếp từ Spotify.

## Tính năng

- Tìm kiếm và phát nhạc từ YouTube, YouTube Music, SoundCloud, Bandcamp và các nguồn `yt-dlp` hỗ trợ.
- Search box tương tác: `/search` mở danh sách ứng viên kèm menu đổi nguồn (YouTube, Spotify, SoundCloud); chọn bài là phát ngay.
- Tìm kiếm Spotify song song với YouTube. Bot so độ tương đồng của tên bài và nghệ sĩ; nếu bằng nhau thì ưu tiên Spotify, còn YouTube chỉ được chọn khi khớp hơn. Metadata Spotify chỉ dùng khi tìm được audio YouTube tương ứng. Bản audio có dấu hiệu khác bản phát hành (instrumental, karaoke, cover, remix, sped up...) bị loại trừ khi chính track Spotify không có các từ khoá đó, và bản có nhãn official audio được ưu tiên khi điểm khớp ngang nhau.
- Thêm `**yt`, `**sp` hoặc `**sc` ở cuối truy vấn để chọn nguồn tìm kiếm. Ví dụ: `/play Blueberry **yt`.
- Hàng đợi, playlist, lặp bài hoặc queue, chỉnh âm lượng và tua bài.
- Mỗi người dùng có thể liên kết Last.fm của riêng mình để nghe now playing và scrobble.
- Chế độ 24/7 tự kết nối lại vào voice channel đã lưu.

## Yêu cầu

- Python 3.11 trở lên
- FFmpeg
- Bot token từ Discord Developer Portal
- Last.fm API key và secret nếu muốn dùng scrobble

Spotify Client ID/Secret không bắt buộc. Mặc định bot dùng dữ liệu công khai của Spotify.

## Chạy bot trên máy cá nhân

### Windows

Cài FFmpeg nếu chưa có:

```powershell
winget install Gyan.FFmpeg
```

Sau đó mở PowerShell tại thư mục project:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Mở file `.env`, điền `DISCORD_TOKEN`, rồi chạy:

```powershell
python main.py
```

### Linux hoặc macOS

Cài FFmpeg và libopus bằng package manager của hệ điều hành. Trên Debian/Ubuntu:

```bash
sudo apt update
sudo apt install ffmpeg libopus0
```

Tạo môi trường Python và cài dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

Điền `DISCORD_TOKEN` trong `.env`, sau đó chạy `python main.py`.

## Cấu hình Discord

1. Tạo application và bot trong [Discord Developer Portal](https://discord.com/developers/applications).
2. Thêm bot vào server với scopes `bot` và `applications.commands`.
3. Bật **Message Content Intent** nếu muốn dùng lệnh prefix.
4. Cấp các quyền View Channels, Send Messages, Embed Links, Read Message History, Connect và Speak.

Slash command toàn cầu đôi khi cần thời gian để xuất hiện. Khi phát triển, đặt `DEV_GUILD_ID` trong `.env` để đồng bộ lệnh vào server thử nghiệm.

## Lệnh thường dùng

| Lệnh | Chức năng |
|---|---|
| `/play <tên hoặc link>` | Tìm và phát bài |
| `/search <từ khoá>` | Mở search box chọn bài để phát |
| `/playlist <link>` | Thêm playlist hoặc album |
| `/queue`, `/nowplaying` | Xem queue và bài đang phát |
| `/pause`, `/resume`, `/skip`, `/stop` | Điều khiển phát nhạc |
| `/seek <thời gian>`, `/volume <mức>` | Tua bài và chỉnh âm lượng |
| `/loop [off/track/queue] [số lượt]` | Lặp bài hoặc queue |
| `/shuffle`, `/remove`, `/clear` | Quản lý queue |
| `/album`, `/artist` | Xem thông tin bài đang phát |
| `/247 on|off|status` | Bật, tắt hoặc kiểm tra chế độ 24/7 |
| `/lastfm` | Xem Last.fm |
| `/stats`, `/history` | Xem thống kê và lịch sử |
| `/help` | Xem hướng dẫn lệnh |

Lệnh prefix mặc định là `m!`; ví dụ `m!play <tên bài>`. Có thể đổi bằng `COMMAND_PREFIX`.

## Last.fm

Tạo API key và shared secret tại [Last.fm API](https://www.last.fm/api/account/create), rồi điền vào `.env`:

```dotenv
LASTFM_API_KEY=...
LASTFM_API_SECRET=...
```

Mỗi người liên kết tài khoản riêng bằng `/lastfm link`, cấp quyền ở Last.fm rồi chạy `/lastfm finish`. Liên kết được lưu trong SQLite theo Discord user ID. Dùng `/lastfm unlink` để gỡ liên kết.

Last.fm chỉ nhận một nghệ sĩ cho mỗi scrobble. Với track có metadata Spotify, bot gửi nghệ sĩ chính đầu tiên và tên album nếu có. Các lượt nghe khác dùng credit nghệ sĩ của nguồn phát; đặt `LASTFM_PRIMARY_ARTIST=true` nếu muốn chỉ gửi nghệ sĩ đầu tiên.

## Spotify và tìm kiếm

Bot không phát stream Spotify trực tiếp. Khi dùng kết quả Spotify, bot tìm audio tương ứng trên YouTube rồi giữ metadata Spotify cho tên bài, nghệ sĩ và album. Nếu Spotify khớp truy vấn hơn YouTube nhưng không tìm thấy audio phù hợp, bot sẽ báo lỗi thay vì phát một bài khác.

Mặc định tìm cả hai nguồn. Dùng `**yt` để chỉ tìm YouTube hoặc `**sp` để chỉ tìm trong catalog Spotify. Ví dụ:

```text
/play Blueberry **yt
/play Blueberry **sp
/play Blueberry **sc
```

### Luồng tìm kiếm

Mỗi truy vấn được tách thành bốn phần: **nguồn** (YouTube/Spotify/SoundCloud/tự động),
**tên bài**, **nghệ sĩ** (có thể bỏ trống) và **link** nếu có.

| Cách dùng | Nguồn tìm | Kết quả |
|---|---|---|
| `tem!p <tên bài>` | tự động: chấm điểm Spotify và YouTube, bên khớp hơn thắng | phát ngay; không ghép được thì mở search box |
| `tem!p <link>` | theo link | phát ngay |
| `tem!s <từ khoá>` (alias `/search`, `tem!find`) | tự động (YouTube) | mở search box |
| `tem!s yt <từ khoá>` | YouTube | mở search box |
| `tem!s sp <từ khoá>` | catalog Spotify → audio YouTube | mở search box |
| `tem!s sc <từ khoá>` | SoundCloud | mở search box |
| `tem!s Nghệ sĩ - Tên bài` | tự động, tách artist/title | mở search box |
| `tem!pl <link>` | playlist/album | thêm cả danh sách |

Trong search box, menu đầu đổi nguồn (tìm lại ngay), menu sau chọn bài để phát.
Chỉ người mở lệnh chọn được, menu hết hạn sau 3 phút.

**Ghép track Spotify → YouTube:** bot lấy 12–15 ứng viên bằng *flat search*
(nhanh gấp khoảng 4 lần so với extract từng video), rồi chấm điểm theo tên bài
(bỏ các nhãn “Official Video/Lyrics/4K…”), nghệ sĩ (so cả tên channel và phần
“Artist - ” trong tiêu đề) và **thời lượng** (lệch quá 40 giây hoặc quá 20% bị loại).
Channel “- Topic” và nhãn official audio được cộng điểm. Nhờ vậy bài trùng tên nhưng
sai nghệ sĩ hoặc sai bản (cover, live, 1 hour, instrumental) bị loại thay vì phát bừa.

**Chuyển bài không khựng:** ngay khi bài hiện tại bắt đầu phát, bot lấy sẵn stream URL
của bài kế tiếp; lúc chuyển bài chỉ dùng URL đã có nên gần như không còn khoảng lặng.
Áp dụng cho cả skip và reconnect 24/7.

## Chế độ 24/7

`/247 on` lưu voice channel vào SQLite để bot có thể kết nối lại sau khi mất kết nối hoặc khởi động lại. Bot cũng kiểm tra trạng thái voice định kỳ để tự phục hồi nếu lỡ sự kiện disconnect. Bài đang phát và queue không được khôi phục sau restart. `/247 off` tắt tự kết nối lại; `/leave` rời voice channel.

## Cấu hình

Các thiết lập nằm trong `.env.example`. Một số biến thường dùng:

| Biến | Mặc định | Chức năng |
|---|---|---|
| `DISCORD_TOKEN` | — | Token của bot |
| `COMMAND_PREFIX` | `m!` | Prefix command |
| `FFMPEG_PATH` | `ffmpeg` | Đường dẫn FFmpeg |
| `YTDLP_PATH` | `yt-dlp` | Đường dẫn yt-dlp |
| `YTDLP_COOKIES_FILE` | — | Cookies nếu YouTube yêu cầu xác minh |
| `DATABASE_PATH` | `data/musicbot.sqlite3` | File SQLite |
| `DEFAULT_VOLUME` | `80` | Âm lượng mặc định |
| `MAX_QUEUE_SIZE` | `500` | Số track tối đa trong queue |
| `MAX_PLAYLIST_SIZE` | `50` | Số track tối đa lấy từ playlist |
| `DEV_GUILD_ID` | — | Server dùng để sync slash command khi phát triển |
| `LASTFM_API_KEY`, `LASTFM_API_SECRET` | — | Cấu hình Last.fm |
| `SPOTIFY_CLIENT_ID`, `SPOTIFY_CLIENT_SECRET` | — | Tùy chọn; dùng Spotify Web API |

## Xử lý sự cố

- **Không tìm thấy yt-dlp:** chạy `python -m pip install -U yt-dlp` trong virtual environment.
- **YouTube yêu cầu đăng nhập:** cập nhật yt-dlp hoặc cấu hình `YTDLP_COOKIES_FILE`.
- **Bot vào voice nhưng không có tiếng:** kiểm tra FFmpeg, libopus và quyền Speak.
- **Slash command chưa xuất hiện:** chờ Discord đồng bộ hoặc đặt `DEV_GUILD_ID` khi phát triển.
- **Last.fm không scrobble:** kiểm tra API key/secret và đảm bảo tài khoản Discord đã liên kết.
- **24/7 không kết nối lại:** kiểm tra bot còn trong server và có quyền Connect/Speak ở voice channel.

Không đưa `.env`, cookies hoặc database chứa session key vào Git.
