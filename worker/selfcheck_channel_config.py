# -*- coding: utf-8 -*-
"""selfcheck_channel_config.py — 채널별 설정 모듈화(순수 리팩토링) 검증 (2026-12-19)

DB·네트워크·외부패키지 없이 `python selfcheck_channel_config.py` 로 실행한다.
- mw_channel_config.py 가 6채널 설정의 단일 기준인지 확인
- 리팩토링 전 현행 동작을 저장한 GOLD(골든)와 업로드 payload·고정댓글·제작회의 fit 기준·
  공개 시간표·계정 매핑·이미지 테마·SNS 설정이 완전히 같은지 비교
- 눈깜빡(nyunkkambbak) 영어 전용 100%(한글 0·defaultLanguage=en·한글 제목 차단) 확인
통과 → OK · exit 0, 실패 → 실패 항목 출력 · exit 1
"""
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import mw_channel_config as C
import mw_a1_images
import mw_a1_meeting
import mw_a1_producer
import mw_publish
import mw_routine_handlers
import mw_sns
import mw_upload
import mw_youtube
import mw_youtube_oauth

GOLD = json.loads(r'''{"channels":{"comma":{"key":"comma","lufs":-15,"max_s":20,"min_s":16,"name":"쉼표의자리","rate":"+12%","voice":"ko-KR-SunHiNeural"},"commafinds":{"key":"commafinds","lufs":-15,"max_s":20,"min_s":16,"name":"쉼표 직구템","rate":"+12%","voice":"ko-KR-SunHiNeural"},"gakkeum":{"key":"gakkeum","lufs":-15,"max_s":20,"min_s":15,"name":"가끔,상추","rate":"-8%","voice":"ko-KR-SunHiNeural"},"lighthouse":{"key":"lighthouse","lufs":-16,"max_s":58,"min_s":50,"name":"등대지기","rate":"-5%","voice":"ko-KR-SunHiNeural"},"nyunkkambbak":{"key":"nyunkkambbak","lufs":-16,"max_s":20,"min_s":15,"name":"눈깜빡","rate":"+10%","voice":"en-US-AriaNeural"},"vector":{"key":"vector","lufs":-16,"max_s":30,"min_s":15,"name":"벡터 라이더 랩","rate":"+12%","voice":"ko-KR-InJoonNeural"}},"consts":{"account_email":{"fishboy917":"fishboy917@gmail.com","lighthouse":"lighthouse.brother@gmail.com"},"channel_account":{"comma":"fishboy917","commafinds":"lighthouse","gakkeum":"fishboy917","lighthouse":"fishboy917","nyunkkambbak":"lighthouse","vector":"fishboy917"},"channel_queries":{"comma":["home organization","small apartment interior","kitchen shelf","laundry room"],"commafinds":["household items","storage basket","kitchen gadget","home products"],"gakkeum":["hydroponic lettuce","hydroponic vegetables","lettuce plants","lettuce growing"],"lighthouse":["senior citizen Korea","home paperwork documents","Korean village senior","pension documents"],"nyunkkambbak":["optical illusion","geometric pattern","optical illusion circles"],"vector":["delivery scooter","food delivery motorcycle","motorcycle helmet","Seoul street scooter"]},"channel_theme":{"comma":"small apartment living, household item in use, tidy bright interior, realistic photo","commafinds":"useful household item on a clean desk, unboxing, bright home, realistic photo","gakkeum":"fresh green lettuce growing in a hydroponic net cup, Korean apartment balcony, winter natural light, cozy healing mood","lighthouse":"warm Korean home with official paper documents and a senior person's hands, realistic photo","nyunkkambbak":"minimal optical illusion shapes, clean bright background, geometric","vector":"delivery rider with scooter and helmet on a Korean city street, real action photo, daylight"},"expected_channel":{"comma":"쉼표의자리","commafinds":"쉼표 직구템","gakkeum":"가끔,상추","lighthouse":"등대지기","nyunkkambbak":"눈깜빡","vector":"벡터 라이더 랩"},"producer_format_version":"v4 (구도F6+레고훅+BGM)","producer_name_to_key":{"가끔,상추":"gakkeum","가끔상추":"gakkeum","눈깜빡":"nyunkkambbak","등대":"lighthouse","등대지기":"lighthouse","벡터":"vector","벡터 라이더 랩":"vector","쉼표 직구템":"commafinds","쉼표의자리":"comma","쉼표직구템":"commafinds"},"product_channels":["comma","commafinds"],"promo_slot_channel":{"promo-1000":"comma","promo-1600":"commafinds"},"publish_schedule":{"comma":{"promo_slot":"promo-1000","times":["10:00"],"weekdays":[1,2,3,4,5,6,7]},"commafinds":{"promo_slot":"promo-1600","times":["16:00"],"weekdays":[1,2,3,4,5,6,7]},"gakkeum":{"times":["10:00","12:00","16:00"],"weekdays":[1,2,3,4,5,6,7]},"lighthouse":{"times":["12:00"],"weekdays":[2,5]},"nyunkkambbak":{"times":["12:00"],"weekdays":[1,2,3,4,5,6,7]},"vector":{"times":["10:00"],"weekdays":[1,4]}},"publish_slots":[{"channel":"comma","slot_key":"publish-1000","time":"10:00","title":"쉼표의자리 공개","weekdays":[1,2,3,4,5,6,7]},{"channel":"vector","slot_key":"publish-1000-vector","time":"10:00","title":"벡터 라이더 랩 공개","weekdays":[1,4]},{"channel":"nyunkkambbak","slot_key":"publish-1200","time":"12:00","title":"눈깜빡 공개","weekdays":[1,2,3,4,5,6,7]},{"channel":"lighthouse","slot_key":"publish-1200-lighthouse","time":"12:00","title":"등대지기 공개","weekdays":[2,5]},{"channel":"commafinds","slot_key":"publish-1600","time":"16:00","title":"쉼표 직구템 공개","weekdays":[1,2,3,4,5,6,7]}],"routine_channel_order":["comma","commafinds","vector","lighthouse","gakkeum","nyunkkambbak"],"routine_channels":{"comma":{"name":"쉼표의자리"},"commafinds":{"name":"쉼표 직구템"},"gakkeum":{"name":"가끔,상추"},"lighthouse":{"name":"등대지기"},"nyunkkambbak":{"name":"눈깜빡"},"vector":{"name":"벡터 라이더 랩"}},"shop23_channels":["lighthouse","vector"],"sns_channel_names":{"comma":"쉼표의자리","commafinds":"쉼표 직구템","gakkeum":"가끔,상추","lighthouse":"등대지기","nyunkkambbak":"눈깜빡","vector":"벡터 라이더 랩"},"sns_channel_sns":{"comma":{"audience":"20~40대 여성, 원룸·자취 살림","handle":"@comma.seat","label":"쉼표의자리"},"commafinds":{"audience":"가성비 직구 꿀템을 찾는 3050 직장인·자취","handle":"@alzzajikgu","label":"쉼표 직구템"},"gakkeum":{"audience":"수경재배·반려식물을 좋아하는 40~50대 여성","handle":"@가끔상추","label":"가끔,상추"},"lighthouse":{"audience":"복지·제도 정보가 필요한 40~70대 시니어","handle":"@등대지기-c4m","label":"등대지기"},"nyunkkambbak":{"audience":"심심한 사람 누구나(글로벌 착시·시각 실험)","handle":"@눈깜빡","label":"눈깜빡"},"vector":{"audience":"배달 플랫폼 구조·세무·정산에 관심 있는 배달 라이더","handle":"@VectorRider3","label":"벡터 라이더 랩"}},"sns_shopping_channels":["comma","commafinds"],"visual_policy":{"comma":{"fail_reason":"실물 이미지/샘플 미확보 — 쇼핑 채널은 실물 이미지가 없으면 제작 후보로 올리지 않는다","kind":"product","label":"실물 상품 사진/샘플"},"commafinds":{"fail_reason":"실물 이미지/샘플 미확보 — 쇼핑 채널은 실물 이미지가 없으면 제작 후보로 올리지 않는다","kind":"product","label":"실물 상품 사진/샘플"},"gakkeum":{"kind":"scene","label":"장면 시각 자료(확보 이미지 또는 A1 자동 실사 소싱)"},"lighthouse":{"fail_reason":"정부·지자체 공식 포스터/공고문 이미지 미확보","kind":"official","label":"정부·지자체 공식 포스터/공고문"},"nyunkkambbak":{"kind":"scene","label":"장면 시각 자료(확보 이미지 또는 A1 자동 실사 소싱)"},"vector":{"kind":"scene","label":"장면 시각 자료(확보 이미지 또는 A1 자동 실사 소싱)"}},"youtube_english_channels":["nyunkkambbak"]},"misc":{"channel_aliases":{"":"vector","가끔상추":"gakkeum","눈깜빡":"nyunkkambbak","등대":"lighthouse","벡터":"vector","쉼표 직구템":"commafinds","없는채널":"vector"},"english_flags":{"comma":false,"commafinds":false,"gakkeum":false,"lighthouse":false,"nyunkkambbak":true,"vector":false},"fallback_nyunkkambbak":{"scenes":[{"text":"8 — look closely","tts":"8. Stare For 5 Seconds — Did It Move?. Look closely."},{"text":"Did you see it?","tts":"Did you see it? Look again."},{"text":"Did you see it? Subscribe!","tts":"Did you see it? Subscribe for more!"}],"title":"Stare For 5 Seconds — Did It Move?"},"meeting_fit_block":"   · 벡터 라이더 랩: 뉴스 헤드라인 요약만 있으면 fail. 그 이슈가 배달 노동자의 생계·현장에 미치는 영향\n     (단가·수수료·배달료·사고·안전·세무·정산 등)을 여러 방면으로 확인·검증한 내용이어야 pass.\n   · 등대지기: 40~70대 시니어의 복지·경제에 직접 쓸모 있는 공식 근거 중심이어야 pass.\n   · 쉼표의자리·쉼표 직구템: 20~40대 여성의 생활에 쓸모 있고 실물 이미지로 상품이 확인돼야 pass.\n   · 가끔,상추: 40~50대 여성의 수경재배·반려식물 취미에 맞아야 pass.\n   · 눈깜빡: 착시·시각 실험 등 심심한 사람 누구나 볼 소재여야 pass.","meeting_fit_tail":"   타겟을 벗어나거나 주제와 무관한 내용이면 fail."},"payload":{"comma":{"categoryId":"26","defaultAudioLanguage":"ko","defaultLanguage":"ko","description":"테스트 제목 Sample Title\n\n쉼표의자리 쇼츠\n참고: https://example.com/item/1\n상품 링크는 프로필(인포크 life.market)에 있어요.\n이미지 출처: Wikimedia Commons — Test (CC BY-SA 3.0)\n\n이 영상은 AI 음성·편집이 사용되었습니다.\n#쉼표의자리 #생활꿀템 #자취꿀템 #원룸살림","tags":["#쉼표의자리","#생활꿀템","#자취꿀템","#원룸살림"],"title":"테스트 제목 Sample Title"},"commafinds":{"categoryId":"26","defaultAudioLanguage":"ko","defaultLanguage":"ko","description":"테스트 제목 Sample Title\n\n쉼표 직구템 쇼츠\n참고: https://example.com/item/1\n상품 링크는 프로필(인포크 life.market)에 있어요.\n이미지 출처: Wikimedia Commons — Test (CC BY-SA 3.0)\n\n이 영상은 AI 음성·편집이 사용되었습니다.\n#쉼표직구템 #알리직구 #직구꿀템 #가성비템","tags":["#쉼표직구템","#알리직구","#직구꿀템","#가성비템"],"title":"테스트 제목 Sample Title"},"gakkeum":{"categoryId":"22","defaultAudioLanguage":"ko","defaultLanguage":"ko","description":"테스트 제목 Sample Title\n\n가끔,상추 쇼츠\n참고: https://example.com/item/1\n이미지 출처: Wikimedia Commons — Test (CC BY-SA 3.0)\n\n이 영상은 AI 음성·편집이 사용되었습니다.\n#가끔상추 #수경재배 #상추키우기 #집에서키우기","tags":["#가끔상추","#수경재배","#상추키우기","#집에서키우기"],"title":"테스트 제목 Sample Title"},"lighthouse":{"categoryId":"27","defaultAudioLanguage":"ko","defaultLanguage":"ko","description":"테스트 제목 Sample Title\n\n등대지기 쇼츠\n참고: https://example.com/item/1\n이미지 출처: Wikimedia Commons — Test (CC BY-SA 3.0)\n\n이 영상은 AI 음성·편집이 사용되었습니다.\n#등대지기 #시니어정보 #복지혜택 #2026년","tags":["#등대지기","#시니어정보","#복지혜택","#2026년"],"title":"테스트 제목 Sample Title"},"nyunkkambbak":{"categoryId":"24","defaultAudioLanguage":"en","defaultLanguage":"en","description":"테스트 제목 Sample Title\n\nA blink-and-miss optical illusion from Blink Lab.\nMore: https://example.com/item/1\nImage credits: Wikimedia Commons — Test (CC BY-SA 3.0)\n\nNarration and editing in this video were made with AI.\n#opticalillusion #illusion #eyetest #visualtest #shorts","tags":["optical illusion","optical illusions","eye test","brain teaser","visual test","mind trick","color illusion","checker shadow illusion","shorts"],"title":"테스트 제목 Sample Title"},"shop23_lighthouse":{"categoryId":"27","defaultAudioLanguage":"ko","defaultLanguage":"ko","description":"이 영상은 쿠팡 파트너스·알리익스프레스 어필리에이트 활동의 일환으로, 구매 발생 시 일정액의 수수료를 받습니다.\n\n테스트 제목 Sample Title\n\n등대지기 쇼츠\n참고: https://example.com/item/1\n상품 링크는 프로필(인포크 life.market)에 있어요.\n이미지 출처: Wikimedia Commons — Test (CC BY-SA 3.0)\n\n이 영상은 AI 음성·편집이 사용되었습니다.\n#등대지기 #시니어정보 #복지혜택 #2026년","tags":["#등대지기","#시니어정보","#복지혜택","#2026년"],"title":"테스트 제목 Sample Title"},"shop23_vector":{"categoryId":"27","defaultAudioLanguage":"ko","defaultLanguage":"ko","description":"이 영상은 쿠팡 파트너스·알리익스프레스 어필리에이트 활동의 일환으로, 구매 발생 시 일정액의 수수료를 받습니다.\n\n테스트 제목 Sample Title\n\n벡터 라이더 랩 쇼츠\n참고: https://example.com/item/1\n상품 링크는 프로필(인포크 life.market)에 있어요.\n이미지 출처: Wikimedia Commons — Test (CC BY-SA 3.0)\n\n이 영상은 AI 음성·편집이 사용되었습니다.\n#배달라이더 #라이더정보 #배달수수료 #벡터라이더랩","tags":["#배달라이더","#라이더정보","#배달수수료","#벡터라이더랩"],"title":"테스트 제목 Sample Title"},"vector":{"categoryId":"27","defaultAudioLanguage":"ko","defaultLanguage":"ko","description":"테스트 제목 Sample Title\n\n벡터 라이더 랩 쇼츠\n참고: https://example.com/item/1\n이미지 출처: Wikimedia Commons — Test (CC BY-SA 3.0)\n\n이 영상은 AI 음성·편집이 사용되었습니다.\n#배달라이더 #라이더정보 #배달수수료 #벡터라이더랩","tags":["#배달라이더","#라이더정보","#배달수수료","#벡터라이더랩"],"title":"테스트 제목 Sample Title"}},"pinned_upload":{"comma":"📌 테스트 제목 Sample Title\n상품 링크는 프로필 인포크(life.market)에 있어요. 광고·제휴 링크가 포함되어 있습니다.\nhttps://example.com/item/1","commafinds":"📌 테스트 제목 Sample Title\n상품 링크는 프로필 인포크(life.market)에 있어요. 광고·제휴 링크가 포함되어 있습니다.\nhttps://example.com/item/1","gakkeum":"📌 테스트 제목 Sample Title\n출처·자료는 영상 설명과 본문을 확인해 주세요. 도움이 되셨다면 구독해 주세요.\nhttps://example.com/item/1","lighthouse":"📌 테스트 제목 Sample Title\n출처·자료는 영상 설명과 본문을 확인해 주세요. 도움이 되셨다면 구독해 주세요.\nhttps://example.com/item/1","nyunkkambbak":"📌 테스트 제목 Sample Title\nEvery illusion here can fool your eyes — did this one?\nSubscribe for a new illusion.\nhttps://example.com/item/1","shop23_lighthouse":"📌 테스트 제목 Sample Title\n영상 속 제품은 프로필 링크(life.market) 등대지기 구역에 있어요. 이 링크로 구매하시면 제가 수수료를 받습니다.\nhttps://example.com/item/1","shop23_vector":"📌 테스트 제목 Sample Title\n영상 속 제품은 프로필 링크(life.market) 벡터 라이더 랩 구역에 있어요. 이 링크로 구매하시면 제가 수수료를 받습니다.\nhttps://example.com/item/1","vector":"📌 테스트 제목 Sample Title\n출처·자료는 영상 설명과 본문을 확인해 주세요. 도움이 되셨다면 구독해 주세요.\nhttps://example.com/item/1"},"pinned_youtube":{"comma":"🛍️ 테스트 제목\n👉 https://example.com/x\n※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 제공받습니다.","commafinds":"🛍️ 테스트 제목\n👉 https://example.com/x\n※ 쿠팡 파트너스 활동의 일환으로 일정액의 수수료를 제공받습니다.","gakkeum":"📌 테스트 제목\n· 사실 하나\n· 사실 둘\n👉 자세한 내용·출처: https://example.com/x\n여러분은 어떻게 생각하시나요? 댓글로 남겨 주세요.","lighthouse":"📌 테스트 제목\n· 사실 하나\n· 사실 둘\n👉 자세한 내용·출처: https://example.com/x\n여러분은 어떻게 생각하시나요? 댓글로 남겨 주세요.","nyunkkambbak":"📌 테스트 제목\n· 사실 하나\n· 사실 둘\n👉 Full source: https://example.com/x\nDid your eyes fool you? Tell me in the comments.","vector":"📌 테스트 제목\n· 사실 하나\n· 사실 둘\n👉 자세한 내용·출처: https://example.com/x\n여러분은 어떻게 생각하시나요? 댓글로 남겨 주세요."}}''')
# 2026-12-20 모듈 4: 쇼핑 2채널 image.theme·queries 교체 반영 (GOLD 한 줄 리터럴 대신 항목만 덮어쓰기)
GOLD["consts"]["channel_theme"]["comma"] = "clean minimalist beauty products and cozy pet lifestyle, bright realistic photo"
GOLD["consts"]["channel_theme"]["commafinds"] = "rugged outdoor camping gear and modern car bike accessories, bright realistic photo"
GOLD["consts"]["channel_queries"]["comma"] = ["olive young beauty product flatlay", "k-beauty skincare texture", "pet supplies product shot", "happy dog toy lifestyle"]
GOLD["consts"]["channel_queries"]["commafinds"] = ["ultralight camping gear setup", "portable outdoor stove equipment", "motorcycle phone mount waterproof", "car interior accessory"]
# 2026-12-24 N1b — 벡터 소개 문구 3트랙 정리(N1) 반영: GOLD 한 줄 리터럴은 그대로 두고 항목만 덮어쓴다
GOLD["consts"]["sns_channel_sns"]["vector"]["audience"] = "수익·생존·현장 뉴스·공감(3트랙)에 관심 있는 배달 라이더"
# 2026-12-24 CN — 가끔,상추 → 오늘의 한 장(뉴스 카드뉴스) 재정의 반영: GOLD 한 줄 리터럴은 그대로 두고 항목만 덮어쓴다
GOLD["channels"]["gakkeum"].update({"name": "오늘의 한 장", "min_s": 20, "max_s": 27})
GOLD["consts"]["expected_channel"]["gakkeum"] = "오늘의 한 장"
GOLD["consts"]["producer_name_to_key"].update({"오늘의 한 장": "gakkeum", "오늘의한장": "gakkeum"})
GOLD["consts"]["routine_channels"]["gakkeum"]["name"] = "오늘의 한 장"
GOLD["consts"]["sns_channel_names"]["gakkeum"] = "오늘의 한 장"
GOLD["consts"]["sns_channel_sns"]["gakkeum"] = {"handle": "@comma.seat", "label": "오늘의 한 장", "audience": "생활·경제 뉴스를 카드 한 장으로 읽는 20~60대"}
GOLD["consts"]["channel_theme"]["gakkeum"] = "clean Korean life cardnews, neutral paper background, simple flat home and daily-life icons, no text"
GOLD["consts"]["channel_queries"]["gakkeum"] = ["korean life tips", "daily life infographic", "home living tips", "korean lifestyle card"]
GOLD["misc"]["meeting_fit_block"] = "   · 벡터 라이더 랩: 주제 3트랙 — A. 수익·생존(라이더 실질 수익·안전 최우선) / B. 뉴스·이슈 / C. 공감·썰 중 하나에 속해야 pass. B 뉴스·이슈는 배달 플랫폼(배민·배달의민족·쿠팡이츠·요기요·배달앱) 또는 배달 라이더의 정책·수수료·배차·약관·단가·정산·등급·보험·의무화 변경과 라이더 안전·현장 수익에 직결되는 이슈만 허용한다. 배달·라이더와 직결되지 않는 일반 노동·제도 뉴스(예: 산재 처리 단축·사회보험 사각지대)는 탈락. 화법은 1인칭 시점 직접 전달 — 제3자 뉴스 요약이 아니라 현장 라이더 본인이 직접 말하고 전하는 느낌('내 콜·내 단가·우리가 현장에서 겪는 일')이어야 pass. 뉴스 헤드라인 요약만 있으면 fail. 그 이슈가 배달 노동자의 생계·현장에 미치는 영향 (단가·수수료·배달료·사고·안전·세무·정산 등)을 여러 방면으로 확인·검증한 내용이어야 pass. 채널 성장·구독자·유튜버 메타 주제는 즉시 탈락.\n   · 등대지기: 주제 범위 — 40~70대 시니어 전용, 크게 복지: ① 복지(기초생활·주거급여·긴급복지·의료비·장기요양·복지주택·공공임대 등 전국 공통 제도) ② 지원금(기초연금·에너지바우처·통신비 감면·정부 지원금 신청) ③ 연금(국민연금·주택연금·퇴직연금·노후 준비) ④ 일자리(시니어 일자리·노인 일자리·재취업 지원) ⑤ 생활 경제(물가·금리·전기·가스·통신비·건강보험료) ⑥ 세금·공과금(연말정산·종합소득세·재산세·자동차세·공과금 감면) 중 하나에 40~70대 시니어 삶에 직접 쓸모 있는 공식 근거 중심이어야 pass. 화법은 시청자 자신(1인칭 기준)의 정보 전달성 — '내가 받을 수 있는지 / 내 연금·지원금이 어떻게 바뀌는지 / 내가 뭘 챙겨야 하는지' 시점으로 전달한다. 단순 건강·운동·식단·다이어트 기사(예: 식단·운동으로 당뇨 발병 위험 감소)는 탈락 — 건강은 지원·제도(건강검진 지원·의료비 지원 등)로 연결될 때만 허용. 특정 시·군·구·읍면동 한정 모집·공고·지원(지자체 공고문)은 탈락. 단순한 내용(물 마셔라·날씨 등)·해법 없는 우울한 주제·젊은 층 주제·의료 진단·치료 지시·투자 추천도 탈락.\n   · 쉼표의자리·쉼표 직구템: 일상에 쓸모 있고 검색량·판매 지표가 검증된 인기 상품이며 실물 이미지로 상품이 확인돼야 pass.\n   · 오늘의 한 장: 전국민 생활·제도·일반 시사·경제·건강 뉴스를 3줄 훅으로 요약한 생활 카드뉴스여야 pass. 등대지기 전용(시니어 복지·지원금·연금·일자리·복지주택·세금·공과금)과 벡터 전용(배달 플랫폼·라이더) 영역 소재·정치·갈등 소재는 fail. 산재 처리·식단·건강 같은 일반 이슈는 이 채널로 배정한다.\n   · 눈깜빡: 착시·시각 실험 등 심심한 사람 누구나 볼 소재여야 pass."
GOLD["payload"]["gakkeum"] = {"title": "테스트 제목 Sample Title", "description": "테스트 제목 Sample Title\n\n오늘의 한 장 쇼츠\n참고: https://example.com/item/1\n이미지 출처: Wikimedia Commons — Test (CC BY-SA 3.0)\n\n이 영상은 AI 음성·편집이 사용되었습니다.\n#오늘의한장 #카드뉴스 #뉴스요약 #생활정보", "tags": ["#오늘의한장", "#카드뉴스", "#뉴스요약", "#생활정보"], "categoryId": "22", "defaultLanguage": "ko", "defaultAudioLanguage": "ko"}

# 2026-12-25 IP — 인포크 폐기·자체 허브 단일화: CTA 문구 교체(프로필 링크 허브) 반영 — GOLD 한 줄 리터럴은 그대로 두고 항목만 덮어쓴다
for _ch in ("comma", "commafinds", "shop23_lighthouse", "shop23_vector"):
    GOLD["payload"][_ch]["description"] = GOLD["payload"][_ch]["description"].replace(
        "상품 링크는 프로필(인포크 life.market)에 있어요.", "상품 링크는 프로필(허브)에 있어요.")
for _ch in ("comma", "commafinds"):
    GOLD["pinned_upload"][_ch] = GOLD["pinned_upload"][_ch].replace(
        "상품 링크는 프로필 인포크(life.market)에 있어요.", "상품 링크는 프로필 허브에 있어요.")
for _ch in ("shop23_lighthouse", "shop23_vector"):
    GOLD["pinned_upload"][_ch] = GOLD["pinned_upload"][_ch].replace(
        "프로필 링크(life.market)", "프로필 링크(허브)")
# 2027-01-02 YR — 해시태그 연도 자동화(#2026년 → #{연도}년): GOLD 픽스처 2곳(lighthouse·shop23_lighthouse)도
#   실행 시점의 KST 연도로 맞춘다(리터럴 #2026년 고정 금지). 연도 주입 테스트는 아래 ⑦.
_YR = C.year_hashtag()
for _ch in ("lighthouse", "shop23_lighthouse"):
    GOLD["payload"][_ch]["description"] = GOLD["payload"][_ch]["description"].replace("#2026년", _YR)
    GOLD["payload"][_ch]["tags"] = [(_YR if _t == "#2026년" else _t) for _t in GOLD["payload"][_ch]["tags"]]
HANGUL = re.compile(r"[\uac00-\ud7a3\u3130-\u318f]")
CH = ["comma", "commafinds", "vector", "lighthouse", "gakkeum", "nyunkkambbak"]
fails = []


def check(name, ok, detail=""):
    if not ok:
        fails.append(str(name) + (f" — {detail}" if detail else ""))


def norm(x):
    return json.loads(json.dumps(x, ensure_ascii=False, default=str, sort_keys=True))


def sample_row(ch, shop23=False):
    meta = {"link": "https://example.com/item/1",
            "images": [{"credit": "Wikimedia Commons — Test (CC BY-SA 3.0)"}]}
    row = {"channel": ch, "title": "테스트 제목 Sample Title", "meta": meta, "status": "approved",
           "slot_key": "", "run_date": "2026-12-19"}
    if shop23:
        meta["publish_track"] = "shop23"
        row["slot_key"] = "shop23-produce-1030"
    return row


# ① 6채널 설정 존재·언어
check("channels6", tuple(C.CHANNEL_ORDER) == tuple(CH) and tuple(C.CHANNEL_CONFIG) == tuple(CH))
for ch in CH:
    conf = C.CHANNEL_CONFIG.get(ch) or {}
    for f in ("key", "name", "name_en", "label", "language", "english", "shopping", "category_id",
              "target", "tone", "voice", "rate", "accent", "bgm", "min_s", "max_s", "lufs",
              "hashtags", "tags", "upload", "pinned", "comment", "visual", "image", "account", "publish"):
        check(f"field {ch}.{f}", f in conf)
    check(f"lang {ch}", conf.get("language") == ("en" if ch == "nyunkkambbak" else "ko"))
    check(f"english {ch}", bool(conf.get("english")) == (ch == "nyunkkambbak"))
check("label", C.CHANNEL_CONFIG["nyunkkambbak"]["label"] == "BLINK LAB")

# ①-b 2026-12-19: 채널별 이미지 정책(SVG·AI·재사용)·BGM 볼륨·대본 규칙 — 눈깜빡만 다르고 나머지 5채널은 현행 그대로
for ch in CH:
    _c = C.CHANNEL_CONFIG.get(ch) or {}
    _pol = _c.get("image_policy") or {}
    _ny = (ch == "nyunkkambbak")
    check(f"image_policy svg {ch}", bool(_pol.get("allow_svg")) == _ny)
    check(f"image_policy pollinations {ch}", bool(_pol.get("allow_pollinations")) == (ch not in ("nyunkkambbak", "gakkeum")))   # 2026-12-24 CN(v1.2) — 오늘의 한 장도 이미지 소싱 0
    check(f"image_policy reuse {ch}", bool(_pol.get("reuse_zoom_ok")) == _ny)
    check(f"bgm_volume {ch}", abs(float(_c.get("bgm_volume")) - 0.10) < 1e-9)
    _sr = _c.get("script_rules") or {}
    check(f"script_rules {ch}", bool(_sr.get("forbid_hangul")) == _ny and bool(_sr.get("subscribe_keywords")) and bool(_sr.get("question_markers")))
check("image_policy_const", C.IMAGE_POLICY.get("nyunkkambbak") == {"allow_svg": True, "allow_pollinations": False, "reuse_zoom_ok": True, "crop_mode": "pad"})
check("crop_mode pad_full shop", all((C.IMAGE_POLICY.get(ch) or {}).get("crop_mode") == "pad_full" for ch in ("comma", "commafinds")))
check("crop_mode pad rest", all((C.IMAGE_POLICY.get(ch) or {}).get("crop_mode") == "pad" for ch in ("vector", "lighthouse", "gakkeum", "nyunkkambbak")))
check("bgm_volumes", all(abs(v - 0.10) < 1e-9 for v in C.BGM_VOLUMES.values()) and len(C.BGM_VOLUMES) == 6)
check("script_rules_helper", C.script_rules("눈깜빡").get("subscribe_keywords") == ["subscribe"]
      and C.script_rules("벡터").get("subscribe_keywords") == ["구독"]
      and C.image_policy("눈깜빡").get("allow_svg") is True
      and C.image_policy("").get("allow_svg") is False)

# ② 골든 비교 — 업로드 payload·고정댓글
for ch in CH:
    try:
        s = mw_upload.build_upload_payload(sample_row(ch))["snippet"]
        got = {"title": s["title"], "description": s["description"], "tags": s["tags"],
               "categoryId": s["categoryId"], "defaultLanguage": s["defaultLanguage"],
               "defaultAudioLanguage": s["defaultAudioLanguage"]}
    except Exception as e:  # noqa: BLE001
        got = f"ERROR {type(e).__name__}: {e}"
    check(f"payload {ch}", got == GOLD["payload"][ch])
    try:
        got = mw_upload.build_pinned_comment(sample_row(ch))
    except Exception as e:  # noqa: BLE001
        got = f"ERROR {type(e).__name__}: {e}"
    check(f"pinned_upload {ch}", got == GOLD["pinned_upload"][ch])
    try:
        got = mw_youtube.build_pinned_comment(ch, "테스트 제목", link="https://example.com/x",
                                              facts=["사실 하나", "사실 둘"])
    except Exception as e:  # noqa: BLE001
        got = f"ERROR {type(e).__name__}: {e}"
    check(f"pinned_youtube {ch}", got == GOLD["pinned_youtube"][ch])
for ch in ("lighthouse", "vector"):
    try:
        s = mw_upload.build_upload_payload(sample_row(ch, True))["snippet"]
        got = {"title": s["title"], "description": s["description"], "tags": s["tags"],
               "categoryId": s["categoryId"], "defaultLanguage": s["defaultLanguage"],
               "defaultAudioLanguage": s["defaultAudioLanguage"]}
    except Exception as e:  # noqa: BLE001
        got = f"ERROR {type(e).__name__}: {e}"
    check(f"payload shop23_{ch}", got == GOLD["payload"]["shop23_" + ch])
    try:
        got = mw_upload.build_pinned_comment(sample_row(ch, True))
    except Exception as e:  # noqa: BLE001
        got = f"ERROR {type(e).__name__}: {e}"
    check(f"pinned_upload shop23_{ch}", got == GOLD["pinned_upload"]["shop23_" + ch])

# ③ 골든 비교 — 상수·조회
c = GOLD["consts"]
try:
    got_list = [
        ("publish_schedule", norm(mw_publish.PUBLISH_SCHEDULE)),
        ("publish_slots", norm(mw_publish.PUBLISH_SLOTS)),
        ("promo_slot_channel", norm(mw_publish.PROMO_SLOT_CHANNEL)),
        ("shop23_channels", norm(mw_publish.SHOP23_CHANNELS)),
        ("channel_account", norm(mw_youtube_oauth.CHANNEL_ACCOUNT)),
        ("expected_channel", norm(mw_youtube_oauth.EXPECTED_CHANNEL)),
        ("account_email", norm(mw_youtube_oauth.ACCOUNT_EMAIL)),
        ("visual_policy", norm(mw_a1_meeting.VISUAL_POLICY)),
        ("product_channels", norm(mw_a1_meeting.PRODUCT_CHANNELS)),
        ("channel_theme", norm(mw_a1_images.CHANNEL_THEME)),
        ("channel_queries", norm(mw_a1_images.CHANNEL_QUERIES)),
        ("sns_channel_names", norm(mw_sns.CHANNEL_NAMES)),
        ("sns_shopping_channels", norm(mw_sns.SHOPPING_CHANNELS)),
        ("sns_channel_sns", norm(mw_sns.CHANNEL_SNS)),
        ("youtube_english_channels", norm(mw_youtube.ENGLISH_CHANNELS)),
        ("routine_channel_order", norm(mw_routine_handlers.CHANNEL_ORDER)),
        ("routine_channels", norm(mw_routine_handlers.CHANNELS)),
        ("producer_name_to_key", norm(mw_a1_producer.NAME_TO_KEY)),
        ("producer_format_version", mw_a1_producer.FORMAT_VERSION),
    ]
except Exception as e:  # noqa: BLE001
    got_list = []
    check("consts_import", False, f"{type(e).__name__}: {e}")
for name, got in got_list:
    check(name, got == c.get(name))

# 2026-12-24 N3 — 등대 뉴스 계약 v5(30~45초) 반영: GOLD 는 항목만 덮어쓴다
GOLD["channels"]["lighthouse"].update({"min_s": 30, "max_s": 45})

m = GOLD["misc"]
for ch in CH:
    try:
        conf = mw_a1_producer._channel(ch)
        got = norm({k: conf.get(k) for k in ("key", "name", "min_s", "max_s", "lufs", "rate", "voice")})
    except Exception as e:  # noqa: BLE001
        got = f"ERROR {type(e).__name__}: {e}"
    check(f"_channel {ch}", got == GOLD["channels"][ch])
try:
    aliases = norm({
        "눈깜빡": mw_a1_producer._channel("눈깜빡").get("key"),
        "쉼표 직구템": mw_a1_producer._channel("쉼표 직구템").get("key"),
        "벡터": mw_a1_producer._channel("벡터").get("key"),
        "등대": mw_a1_producer._channel("등대").get("key"),
        "가끔상추": mw_a1_producer._channel("가끔상추").get("key"),
        "없는채널": mw_a1_producer._channel("없는채널").get("key"),
        "": mw_a1_producer._channel("").get("key"),
    })
except Exception as e:  # noqa: BLE001
    aliases = f"ERROR {type(e).__name__}: {e}"
check("aliases", aliases == m["channel_aliases"])
try:
    flags = {ch: bool(mw_a1_producer._english_channel(mw_a1_producer._channel(ch))) for ch in CH}
except Exception as e:  # noqa: BLE001
    flags = f"ERROR {type(e).__name__}: {e}"
check("english_flags", flags == m["english_flags"])
check("fit_criteria_text", C.fit_criteria_text() == m["meeting_fit_block"])
check("meeting_prompt_placeholder", "{fit_criteria}" in mw_a1_meeting.MEETING_PROMPT
      and m["meeting_fit_tail"] in mw_a1_meeting.MEETING_PROMPT)
try:
    probe = mw_a1_meeting.MEETING_PROMPT.format(
        today="2026-12-19", channel_name="눈깜빡", target="t", topic="x", memo="m", link="",
        images_desc="i", visual_label="v", fit_criteria=C.fit_criteria_text())
    check("meeting_prompt_render", m["meeting_fit_block"] in probe)
except Exception as e:  # noqa: BLE001
    check("meeting_prompt_render", False, f"{type(e).__name__}: {e}")

# ④ 눈깜빡 영어 전용 100%
try:
    en_row = sample_row("nyunkkambbak")
    en_row["title"] = "Checker Shadow Illusion — Are A And B The Same?"
    en_payload = mw_upload.build_upload_payload(en_row)
    en_text = (json.dumps(en_payload, ensure_ascii=False)
               + mw_upload.build_pinned_comment(en_row)
               + mw_youtube.build_pinned_comment("nyunkkambbak", en_row["title"], link=""))
    check("english_no_hangul", not HANGUL.search(en_text))
    check("english_lang", en_payload["snippet"]["defaultLanguage"] == "en")
    kr_row = sample_row("nyunkkambbak")
    kr_row["title"] = "체커 그림자 착시"
    check("validate_hangul_title",
          len(mw_upload.validate_payload(mw_upload.build_upload_payload(kr_row), english=True)) >= 1)
    check("validate_script_hangul", mw_a1_producer._validate_script(
        {"title": "체커 그림자 착시", "scenes": [
            {"text": "Did you see it?", "tts": "Did you see it?", "image_query": "optical illusion"},
            {"text": "Subscribe", "tts": "Did you see it? Subscribe for more!", "image_query": "optical illusion"}]},
        english=True) is False)
    fb = mw_a1_producer._fallback_script({"topic": "체커 그림자 착시 — 두 회색 사각형 A와 B는 같은 색",
                                          "memo": "8~10초 루프", "slot_title": "", "link": ""},
                                         mw_a1_producer._channel("nyunkkambbak"), 9)
    check("fallback_nyunkkambbak_golden", norm(fb) == m["fallback_nyunkkambbak"])
    check("fallback_nyunkkambbak_no_hangul", not HANGUL.search(json.dumps(fb, ensure_ascii=False)))
except Exception as e:  # noqa: BLE001
    check("english_checks", False, f"{type(e).__name__}: {e}")

# ⑤ 채널별 QM·제작회의 규정 분리 1단계 — 6채널 산출 프롬프트가 골든(작업 전)과 100% 같은가
_gold_path = HERE / "state" / "prompt_golden_20261220.json"
if os.environ.get("LAB_UPDATE_PROMPT_GOLDEN") == "1" and _gold_path.exists():
    try:
        _g0 = json.loads(_gold_path.read_text(encoding="utf-8"))
        _job0 = {"topic": "주제", "images_meta": [{"source": "wikimedia", "credit": "c", "prompt": "p", "desc": "d"}]}
        _script0 = {"title": "제목", "scenes": [{"text": "t1", "tts": "tts1", "image_prompt": "ip1"},
                                                {"text": "t2", "tts": "tts2", "image_prompt": "ip2"}]}
        for ch in CH:
            _conf0 = mw_a1_producer._channel(ch)
            _g0.setdefault(ch, {})["audit"] = mw_a1_producer._audit_prompt(_job0, _conf0, _script0, _job0["images_meta"])
            _g0[ch]["meeting"] = mw_a1_meeting.MEETING_PROMPT.format(
                today="2026-12-20", channel_name=_conf0["name"], target=_conf0.get("target") or "",
                topic="주제", memo="m", link="", images_desc="i", visual_label="v",
                fit_criteria=(_conf0.get("meeting") or {}).get("fit_criteria") or C.fit_criteria_text())
        _gold_path.write_text(json.dumps(_g0, ensure_ascii=False, indent=1), encoding="utf-8")
        print("PROMPT GOLDEN UPDATED")
    except Exception as e:  # noqa: BLE001
        print("PROMPT GOLDEN UPDATE FAILED:", type(e).__name__, e)
if _gold_path.exists():
    try:
        _g = json.loads(_gold_path.read_text(encoding="utf-8"))
        _job = {"topic": "주제", "images_meta": [{"source": "wikimedia", "credit": "c", "prompt": "p", "desc": "d"}]}
        _script = {"title": "제목", "scenes": [{"text": "t1", "tts": "tts1", "image_prompt": "ip1"},
                                               {"text": "t2", "tts": "tts2", "image_prompt": "ip2"}]}
        for ch in CH:
            conf = mw_a1_producer._channel(ch)
            a = mw_a1_producer._audit_prompt(_job, conf, _script, _job["images_meta"])
            check(f"golden audit {ch}", a == _g[ch]["audit"], f"{len(a)} vs {len(_g[ch]['audit'])}")
            m = mw_a1_meeting.MEETING_PROMPT.format(
                today="2026-12-20", channel_name=conf["name"], target=conf.get("target") or "",
                topic="주제", memo="m", link="", images_desc="i", visual_label="v",
                fit_criteria=(conf.get("meeting") or {}).get("fit_criteria") or C.fit_criteria_text())
            check(f"golden meeting {ch}", m == _g[ch]["meeting"])
            check(f"qm block {ch}", bool((conf.get("qm") or {}).get("items")) and (conf.get("meeting") or {}).get("fit_criteria"))
    except Exception as e:  # noqa: BLE001
        check("golden prompt compare", False, f"{type(e).__name__}: {e}")

# ⑥ 2026-12-20 모듈 1·4·5 설정 존재 확인
check("news_target_filter", set(C.NEWS_TARGET_FILTER) == {"lighthouse", "vector", "gakkeum"} and bool(C.NEWS_TARGET_FILTER["lighthouse"]["exclude"]) and bool(C.NEWS_TARGET_FILTER["gakkeum"]["exclude"]))
check("topic_traffic", C.TOPIC_TRAFFIC["vector"]["days_within"] == 3 and C.TOPIC_TRAFFIC["lighthouse"]["official_required"] is True)
check("fallback_topics", all(C.FALLBACK_TOPICS.get(k) for k in ("vector", "lighthouse")))
check("quality_meta_keywords", "채널 성장" in C.QUALITY_META_KEYWORDS and C.QUALITY_CONCRETE_NUMBER_CHANNELS == ("lighthouse",))
check("auto_source_excluded", C.AUTO_SOURCE_EXCLUDED == ("gakkeum",))
check("sourcing_top_n", C.SOURCING_TOP_N == 5)

# ⑦ 2027-01-02 YR — 해시태그 연도 자동화: KST 기준 '#{연도}년' (연도 주입 테스트 2027·2028·연말 경계)
from datetime import datetime as _dt, timezone as _tz  # noqa: E402
check("year_hashtag_now", C.year_hashtag() == "#%d년" % _dt.now(C._KST).year)
check("year_hashtag_2027", C.year_hashtag(_dt(2027, 1, 2, 17, 0, tzinfo=C._KST)) == "#2027년")
check("year_hashtag_2028", C.year_hashtag(_dt(2028, 3, 1, 0, 0, tzinfo=C._KST)) == "#2028년")
check("year_hashtag_kst_boundary", C.year_hashtag(_dt(2027, 12, 31, 15, 30, tzinfo=_tz.utc)) == "#2028년")
check("lighthouse_hashtag_token", C.CHANNEL_CONFIG["lighthouse"]["hashtags"][-1] == C.YEAR_HASHTAG_TOKEN
      and not any("2026년" in str(_t) for _t in C.CHANNEL_CONFIG["lighthouse"]["hashtags"]))
for _yr in (2027, 2028):
    _now = _dt(_yr, 1, 2, 12, 0, tzinfo=C._KST)
    _exp = "#%d년" % _yr
    _tags = C.resolve_hashtags(C.CHANNEL_CONFIG["lighthouse"]["hashtags"], now=_now)
    check(f"resolve_hashtags_{_yr}", len(_tags) == 4 and _tags[-1] == _exp)
check("payload_year_now", C.year_hashtag() in mw_upload.build_upload_payload(sample_row("lighthouse"))["snippet"]["description"]
      and "#2026년" not in mw_upload.build_upload_payload(sample_row("lighthouse"))["snippet"]["description"])
check("payload_shop23_year_now", C.year_hashtag() in mw_upload.build_upload_payload(sample_row("lighthouse", True))["snippet"]["description"])

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("OK")
