"""Exercise the actual HTTP/3 response and scope through a local UDP listener."""
import asyncio
from tests.fixtures_third_party.wt_stream_client import probe_wt_stream
from tigrcorn.config.load import build_config
from tigrcorn.server.runner import TigrCornServer
from tigrcorn.transports.quic.handshake import generate_self_signed_certificate

def choose(offers):
    if "chat.v1" not in offers:
        raise ValueError("chat.v1 required")
    return "chat.v1"

def test_select_before_connect_and_deny_incompatible_offers(tmp_path):
    seen=[]
    async def app(scope, receive, send):
        seen.append(scope["ext"]["webtransport"])
        connect = await receive()
        await send({"type":"webtransport.accept","session_id":connect["session_id"]})
        while True:
            event=await receive()
            if event["type"]=="webtransport.stream.receive":
                await send({"type":"webtransport.stream.send","stream_id":event["stream_id"],
                            "session_id":connect["session_id"],"data":event["data"],"more":False})
            elif event["type"] in ("webtransport.close","webtransport.disconnect"):
                return
    app.webtransport_protocol_routes={"/wt":choose}

    async def exercise():
        cert,key=generate_self_signed_certificate("server.example")
        certfile,keyfile=tmp_path/"server.pem",tmp_path/"key.pem"
        certfile.write_bytes(cert)
        keyfile.write_bytes(key)
        config=build_config(transport="udp",host="127.0.0.1",port=0,lifespan="off",
                            http_versions=["3"],protocols=["webtransport"],
                            ssl_certfile=str(certfile),ssl_keyfile=str(keyfile),
                            webtransport_profiles=["ietf-current"])
        server=TigrCornServer(app,config)
        await server.start()
        try:
            port=server._listeners[0].transport.get_extra_info("sockname")[1]
            for i,(offered,status) in enumerate(((b'"other"',406),(b'bad',400),(b'"other", "chat.v1"',200))):
                response=await probe_wt_stream("127.0.0.1",port,trusted_certificates=[cert],
                    local_cid=f'wtproto{i}'.encode(),extra_connect_headers=((b"wt-available-protocols",offered),))
                assert response.status==status
                if status==200:
                    assert dict(response.headers)[b"wt-protocol"]==b'"chat.v1"'
        finally:
            await server.close()
    asyncio.run(exercise())
    assert len(seen)==1
    assert seen[0]["offered_protocols"]==["other","chat.v1"]
    assert seen[0]["selected_protocol"]=="chat.v1"
