# -*- coding: utf-8 -*-
"""港股个股数据抓取（东财 / 新浪 / 百度 / 披露易），失败项记日志不中断。fetch_data.py 只管 A 股，港股用这个。
用法：python fetch_hk.py <代码如03918> <输出目录> [同行港股代码 ...] [--sub=上市子公司代码1,代码2] [--no-reports] [--no-numbers]
产出：
  price.csv            日线（不复权；东财断连回退新浪）  列：日期,open,最高,最低,收盘,volume,amount
  price_qfq.csv        前复权日线（算长期涨跌用）
  fin_利润表/资产负债表/现金流量表.csv   东财港股三大表长表（REPORT_DATE, STD_ITEM_NAME, AMOUNT；年度 + 中期）
  indicator_hk.csv     东财港股财务指标（按报告期）
  val_pe_ttm.csv / val_pb.csv / val_mcap.csv   百度估值序列（近十年，5 天一点）
  dividend.csv         东财派息记录（含每股派息、币种、除净日）
  profile.csv          公司资料
  comp_<代码>_*.csv    同行：利润表、资产负债表（年度）+ 百度 PE/PB
  fx.csv               人民银行人民币中间价（港元、美元，每 100 外币；截止日汇率从这里取）
  sub_<代码>_mcap.csv  --sub 给的上市子公司百度总市值（控股公司对比子公司市值用）
  reports/             从披露易（hkexnews）自动下载最新年报与中期报告 PDF 并调用 report_cut.py 切段（--no-reports 跳过）
读表底稿：抓完跑 python extract_facts_hk.py <工程> → <工程>/facts.md。
  fetch_log.json"""
import io, json, os, re, sys, time, traceback, urllib.request, urllib.parse
from datetime import datetime, timedelta
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
import warnings; warnings.filterwarnings('ignore')
import akshare as ak

args = [a for a in sys.argv[1:] if not a.startswith('--')]
flags = {a for a in sys.argv[1:] if a.startswith('--') and '=' not in a}
opt = dict(a[2:].split('=', 1) for a in sys.argv[1:] if a.startswith('--') and '=' in a)
subs = [x.zfill(5) for x in opt.get('sub', '').split(',') if x]
if len(args) < 2 or not args[0].isdigit(): sys.exit(__doc__)
code, OUT, peers = args[0].zfill(5), args[1], [p.zfill(5) for p in args[2:]]   # 港股代码补足 5 位：3918 → 03918
os.makedirs(OUT, exist_ok=True)
log = {}

def grab(name, fn, *a, **k):
    for i in range(3):
        try:
            df = fn(*a, **k)
            if df is None or len(df) == 0: raise ValueError('空表')
            df.to_csv(os.path.join(OUT, name), index=False, encoding='utf-8-sig')
            log[name] = len(df); print('ok', name, len(df)); return df
        except Exception as e:
            print('retry', name, i, repr(e)[:160]); time.sleep(2 + 2 * i)
    log[name] = 'FAIL: ' + traceback.format_exc(limit=1)[-200:]
    return None

def price(nm, adj):
    df = grab(nm, ak.stock_hk_hist, symbol=code, period='daily', start_date='20000101', end_date='20991231', adjust=adj)
    if df is not None:
        df = df[['日期', '开盘', '最高', '最低', '收盘', '成交量', '成交额']]
        df.columns = ['日期', 'open', '最高', '最低', '收盘', 'volume', 'amount']
    else:   # 新浪回退
        df = grab(nm, ak.stock_hk_daily, symbol=code, adjust=adj)
        if df is None: return
        df = df.rename(columns={'date': '日期', 'high': '最高', 'low': '最低', 'close': '收盘'})
        df = df[['日期', 'open', '最高', '最低', '收盘', 'volume'] + (['amount'] if 'amount' in df else [])]
    df.to_csv(os.path.join(OUT, nm), index=False, encoding='utf-8-sig')

def fetch_hkex_reports():
    """从披露易（hkexnews）自动下载最新年报与中期报告 PDF 并调 report_cut.py 切段"""
    hdr = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
    def get_text(url):
        req = urllib.request.Request(url, headers=hdr)
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read().decode('utf-8', errors='replace')
    try:
        raw = get_text(f'https://www1.hkexnews.hk/search/prefix.do?callback=cb&lang=ZH&type=A&name={code}&market=SEHK')
        m = re.search(r'"stockId"\s*:\s*(\d+)', raw)
        if not m:
            log['reports'] = 'FAIL: 披露易未查到 stockId'; print('report fail: no stockId'); return
        sid = m.group(1)
        to_d = datetime.now().strftime('%Y%m%d')
        fr_d = (datetime.now() - timedelta(days=760)).strftime('%Y%m%d')
        q = urllib.parse.urlencode({
            'sortDir': 0, 'sortByOptions': 'DateTime', 'category': 0, 'market': 'SEHK',
            'stockId': sid, 'documentType': -1, 'fromDate': fr_d, 'toDate': to_d,
            'title': '', 'searchType': 0, 't1code': 40000, 't2Gcode': -2, 't2code': -2,
            'rowRange': 50, 'lang': 'ZH',
        })
        res = json.loads(get_text('https://www1.hkexnews.hk/search/titleSearchServlet.do?' + q))
        rows = json.loads(res.get('result') or '[]')
        picked = {}
        for r in rows:
            title = (r.get('TITLE') or '').strip()
            link = (r.get('FILE_LINK') or '').strip()
            if not link.lower().endswith('.pdf'): continue
            if 'annual' not in picked and re.search(r'年報|年报|年度報告|年度报告', title) and not re.search(r'環境|环境|社會|社会|管治|ESG|概要|摘要|通知|函件|補充|补充', title):
                picked['annual'] = (title, link)
            elif 'interim' not in picked and re.search(r'中期報告|中期报告|中報|中报', title) and not re.search(r'業績公告|业绩公告|概要|摘要|通知|函件|補充|补充', title):
                picked['interim'] = (title, link)
            if len(picked) == 2: break
        if not picked:
            log['reports'] = 'FAIL: 未匹配到年报/中期报告 PDF'; print('report fail: no pdf matched'); return
        rdir = os.path.join(OUT, 'reports'); os.makedirs(rdir, exist_ok=True)
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import report_cut
        extra_notes = [x for x in opt.get('notes', '').split(',') if x]
        done = {}
        for kind, (title, link) in picked.items():
            safe = re.sub(r'[\\/:*?"<>|\s]+', '_', title)[:60]
            pdf_p = os.path.join(rdir, f'{safe}.pdf')
            url = link if link.startswith('http') else 'https://www1.hkexnews.hk' + link
            if not os.path.exists(pdf_p):
                req = urllib.request.Request(url, headers=hdr)
                with urllib.request.urlopen(req, timeout=60) as resp, open(pdf_p, 'wb') as fp:
                    fp.write(resp.read())
            msg = report_cut.cut(pdf_p, rdir, safe, extra_notes)
            done[kind] = msg; print('report ok:', msg)
        log['reports'] = done
    except Exception as e:
        log['reports'] = 'FAIL: ' + repr(e)[:200]; print('report fail:', repr(e)[:160])

if '--no-numbers' not in flags:
    price('price.csv', '')
    price('price_qfq.csv', 'qfq')
    for st in ('利润表', '资产负债表', '现金流量表'):
        grab(f'fin_{st}.csv', ak.stock_financial_hk_report_em, stock=code, symbol=st, indicator='报告期')
    grab('indicator_hk.csv', ak.stock_financial_hk_analysis_indicator_em, symbol=code, indicator='报告期')
    for ind, nm in (('市盈率(TTM)', 'val_pe_ttm.csv'), ('市净率', 'val_pb.csv'), ('总市值', 'val_mcap.csv')):
        grab(nm, ak.stock_hk_valuation_baidu, symbol=code, indicator=ind, period='近十年')
    grab('dividend.csv', ak.stock_hk_dividend_payout_em, symbol=code)
    grab('profile.csv', ak.stock_hk_company_profile_em, symbol=code)
    def fx():
        df = ak.currency_boc_safe()
        return df[['日期', '港元', '美元']].tail(4000)
    grab('fx.csv', fx)
    for p in peers:
        grab(f'comp_{p}_is.csv', ak.stock_financial_hk_report_em, stock=p, symbol='利润表', indicator='年度')
        grab(f'comp_{p}_bs.csv', ak.stock_financial_hk_report_em, stock=p, symbol='资产负债表', indicator='年度')
        grab(f'comp_{p}_pe.csv', ak.stock_hk_valuation_baidu, symbol=p, indicator='市盈率(TTM)', period='近十年')
        grab(f'comp_{p}_pb.csv', ak.stock_hk_valuation_baidu, symbol=p, indicator='市净率', period='近十年')
    for p in subs:
        grab(f'sub_{p}_mcap.csv', ak.stock_hk_valuation_baidu, symbol=p, indicator='总市值', period='近十年')

if '--no-reports' not in flags:
    fetch_hkex_reports()
with open(os.path.join(OUT, 'fetch_log.json'), 'w', encoding='utf-8') as fp: json.dump(log, fp, ensure_ascii=False, indent=1)
fails = [k for k, v in log.items() if str(v).startswith('FAIL')]
if fails: print('失败项（详见 fetch_log.json）：', '、'.join(fails))
