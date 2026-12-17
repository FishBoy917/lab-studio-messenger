import hashlib, json, re, sys
def parse(t):
    t = ' '.join(t.split())
    m = re.search(r'(\d{4})[-.](\d{1,2})[-.](\d{1,2})', t) or re.search(r'(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일', t)
    date = '%04d-%02d-%02d' % tuple(int(x) for x in m.groups()) if m else None
    m = re.search(r'([0-9][0-9,]*)\s*원', t)
    amt = int(m.group(1).replace(',', '')) if m else None
    card = '체크' if '체크' in t else '신용' if '신용' in t else '불명'
    m = re.search(r'(\d+)\s*개월', t)
    inst = m.group(1) + '개월' if m else ('일시불' if '일시불' in t else '불명')
    why = []
    if amt is None or amt >= 50000: why.append('5만원 이상' if amt else '금액 미확인')
    if card == '불명': why.append('카드 불명')
    if inst == '불명': why.append('할부 불명')
    return {'date': date, 'vendor': t.split()[0] if t else '', 'amount_krw': amt,
            'card_type': card, 'installment': inst, 'needs_review': bool(why),
            'review_reason': ', '.join(why), 'hash': hashlib.sha256(t.encode('utf-8')).hexdigest()[:12]}
def main(args):
    if args and args[0] == '--selftest':
        a = parse('쿠팡 23,900원 2026-12-15 신한카드(신용) 일시불')
        b = parse('한국전력 2026년 12월 25일 41,320원 KB국민 체크카드 일시불')
        c = parse('알리 129,000원 2026.12.16 KB국민 체크카드 3개월')
        d = parse('쿠팡 23,900원 2026-12-15 신한카드(신용) 일시불')
        ok = (a['card_type'] == '신용' and a['installment'] == '일시불' and a['needs_review'] is False
              and b['card_type'] == '체크' and b['amount_krw'] == 41320 and b['needs_review'] is False
              and c['installment'] == '3개월' and c['needs_review'] is True
              and d['hash'] == a['hash'])
        print('selftest', 'ok' if ok else 'fail')
        return 0 if ok else 1
    for path in args:
        with open(path, encoding='utf-8') as fh:
            print(json.dumps(parse(fh.read()), ensure_ascii=False))
    return 0
if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
