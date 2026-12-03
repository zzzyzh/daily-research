import argparse
import json
from . import store

def main():
    parser=argparse.ArgumentParser(description='Daily Research · Zotero research inbox')
    sub=parser.add_subparsers(dest='command')
    serve=sub.add_parser('serve'); serve.add_argument('--port',type=int,default=8787)
    sync=sub.add_parser('sync'); sync.add_argument('--date',default=None)
    sub.add_parser('library')
    args=parser.parse_args(); store.init_db()
    if args.command=='sync':
        from .service import synchronize
        result=synchronize(args.date); print(json.dumps(result,ensure_ascii=False,indent=2))
        if result and result['status']=='error': raise SystemExit(1)
    elif args.command=='library':
        from .service import refresh_library,profile
        refresh_library(); print(json.dumps(profile(),ensure_ascii=False,indent=2))
    else:
        import uvicorn
        uvicorn.run('daily_paper.app:app',host='127.0.0.1',port=getattr(args,'port',8787))

if __name__=='__main__': main()
