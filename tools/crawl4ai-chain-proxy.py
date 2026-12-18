import asyncio, base64, os, socket
from urllib.parse import urlparse, unquote
u = urlparse(os.environ["HTTPS_PROXY"])
AUTH = base64.b64encode(f"{unquote(u.username)}:{unquote(u.password)}".encode()).decode()
# 上游出口代理地址：优先解析 HTTPS_PROXY 主机名（VM 替换后 fake-IP
# 网关可能变化），解析失败回退审计实测网关 198.19.0.1:3128。
try:
    _infos = socket.getaddrinfo(u.hostname, u.port or 3128, proto=socket.IPPROTO_TCP)
    UP = (_infos[0][4][0], u.port or 3128)
except Exception:
    UP = ("198.19.0.1", 3128)

async def pipe(r, w):
    try:
        while True:
            d = await r.read(65536)
            if not d: break
            w.write(d); await w.drain()
    except Exception: pass
    finally:
        try: w.close()
        except Exception: pass

async def handle(cr, cw):
    try:
        line = await cr.readline()
        if not line: return
        method, target, ver = line.decode().strip().split(" ", 2)
        headers = b""
        while True:
            h = await cr.readline()
            if h in (b"\r\n", b"\n", b""): break
            headers += h
        ur, uw = await asyncio.open_connection(*UP)
        if method == "CONNECT":
            uw.write(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\nProxy-Authorization: Basic {AUTH}\r\nProxy-Connection: keep-alive\r\n\r\n".encode())
            await uw.drain()
            resp = await ur.readline()
            while True:
                h = await ur.readline()
                if h in (b"\r\n", b"\n", b""): break
            if b" 200" not in resp:
                cw.write(resp + b"\r\n"); await cw.drain(); return
            cw.write(b"HTTP/1.1 200 Connection Established\r\n\r\n"); await cw.drain()
        else:
            uw.write(line + headers + f"Proxy-Authorization: Basic {AUTH}\r\n\r\n".encode()); await uw.drain()
        await asyncio.gather(pipe(cr, uw), pipe(ur, cw))
    except Exception:
        try: cw.close()
        except Exception: pass

async def main():
    s = await asyncio.start_server(handle, "127.0.0.1", 18080)
    print("chain proxy on 18080", flush=True)
    await s.serve_forever()
asyncio.run(main())
