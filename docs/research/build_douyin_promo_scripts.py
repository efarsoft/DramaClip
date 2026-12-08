from pathlib import Path
from html import escape

OUT = Path(r"D:\PersonProjects\DramaClip\docs\research\douyin-promo-accounts-scripts-2026-12-02.xml")

groups = [
    ("（一）解说号：把一部剧讲成一条完整因果链", [
        ("不知名的解说家", "https://www.douyin.com/user/MS4wLjABAAAATcxTyxtBm10vpFr0qDAyajUCSbuwjDMEO_w0o2GdKNI", "8 分半完整解说｜热门短剧推荐", "7713767741144026431", "3.4万", "长解说不靠快剪，靠一部剧的完整因果链留人。"),
        ("静儿说剧", "https://www.douyin.com/user/MS4wLjABAAAA9yJ0QoqtPXl6OWtj3f3zhSJ9n-C_Aak7l0foGRJT9wA", "小女孩总翻垃圾桶捡鸡叉骨，老板的一次善举改变了她一生", "7698729201364706041", "3.3万", "善意、惨剧、夺产三段递进，每 30 秒加一个事实。"),
        ("球球影探", "https://www.douyin.com/user/MS4wLjABAAAAmZ8PZOVqostDhm0xEgUpFXP1J-wCICzLM6g6Ka3J_hYWsEYOjflxTPPX7ipEjv-8", "亲哥把弟弟推去喂虎，谁知小伙坠崖反倒开启逆袭", "7706842655524359464", "9.1万", "一个视觉符号撑起高概念，开头就把最大反差抛出。"),
        ("暮色解说", "https://www.douyin.com/user/MS4wLjABAAAAfnBNINaiNvKS-myv951KwCuOD9fwnvgI4BQ33eb0-_NY_eJeKsAepullUol1lOHk", "儿媳因公公不分房给她，竟停了他的续命套餐", "7611950591962533146", "2.3万", "极端不公加极端反制，前 5 秒给全片最大动作。"),
        ("可乐哥", "https://www.douyin.com/user/MS4wLjABAAAANRwt_b8Jdv_9N9jghtTlbh1g03YiTz23kN6YytVW2zY", "太阳胎记认亲（2:35 完整解说）", "7700661055080418595", "1.4万", "胎记、试探、DNA、救子，四步证据链推进。"),
        ("香姐影视", "https://www.douyin.com/user/MS4wLjABAAAA8ujgN-MoVvnZ4YPXtBaMt2enJ6InMaMoDtpcYcE9JaTmYs5WIuCaLuerNzOT6drA", "小乞丐替嫁，竟意外查出夫君身中剧毒", "7666666221648145593", "3897", "替嫁、神医、毒杀，类型叠加但主线始终是报恩。"),
    ]),
    ("（二）盘点与推荐号：卖的是选剧服务", [
        ("陈荔枝儿", "https://www.douyin.com/user/MS4wLjABAAAAC54gOeuohH2AcQeEwbljXowlQHuaJDJ1o5dq6-9fQJH1Rnx0pwN-EC-oNb8Mb67Q", "11月短剧总结，15部必看的爆款高质量精选短剧", "7713923863209707072", "1.0万", "15 部按类型和人群分组，一部一句评价，强主观安利。"),
        ("猫咪陪你追剧", "https://www.douyin.com/user/MS4wLjABAAAAvj0OqBqms37vcnC7UFMVAWUoLpmSAMXI8AbhZW6RciSKEEDScKB9AIRZrJiTyqYb", "热门短剧推荐（9:55 长解说）", "7713949076324125961", "1729", "靠长时长和沉浸感替代强剪辑，适合睡前场景。"),
        ("甜玺", "https://www.douyin.com/user/MS4wLjABAAAA5z590vFtOtXlTldUi_NmLIXg3CYpGMXNoYdFEslHUB-t2WboYmn3aK_3gaj70zq6", "2026年漫剧年度盘点谁才是你心中的第一名", "7713952252343356726", "3395", "排名加争议点，评论区自然吵起来。"),
    ]),
    ("（三）单集与剧场号：一集一个钩子，连续更新", [
        ("无恙", "https://www.douyin.com/user/MS4wLjABAAAAj1L2uwxbZBdQG0uo-GDL_1QE5lIDkbdUNsSodks0P3Oce0aQshhd64SyCRvKKeVC", "第2集｜这个多少钱啊？", "7713365993049438336", "7.6万", "90 秒单场景，父女错认加疾病信息差。"),
        ("州州短剧", "https://www.douyin.com/user/MS4wLjABAAAA-kL-wbJJTuQYq6eyyrOov1IXoCBoMLq9qy1o7VDg4e_GT1d2nt48sVsg1RmhMMCE", "同学会前女友让我当司机", "7712753669392928019", "2499", "同学会打脸，旧账加隐藏身份，20 秒一次羞辱。"),
        ("晶派追剧", "https://www.douyin.com/user/MS4wLjABAAAAto78aZrRVZvODc-rxtxeokCPDPlTxc70vGoLb2Y4Pbtv0EQgssXe7Jr_fqInxheV", "原来她暗恋七年，留在这座城只为能多见他一面", "7713924380601879817", "2008", "9 分钟长剧，暗恋加临场换人，靠慢热情绪。"),
        ("德馨剧场", "https://www.douyin.com/user/MS4wLjABAAAAxHca8XueZPwNVgMxwMQQ9dgeuVsWGPavbMHiejlNuNXXRK0nnx52th2Mmdfmqobe", "［高质量短剧］火爆现言总裁完结短剧，不近女色的白切黑追妻之路，超级甜！", "7712888438214642954", "23", "替身女友把恋爱当项目，数字目标制造爽点。"),
        ("小追剧场", "https://www.douyin.com/user/MS4wLjABAAAAPb7Q9u5TzujC8fNzfz0XIi9pMJlPo13nkcU7LwEZc3ow65z513dXlYKv9qZsgBG8", "保姆拿雇主豪宅给儿子当婚房，正主一进门全露馅了", "7712288164576054569", "2076", "身份错位加正主上门，单一场景完成审判。"),
        ("昭锋微剧场", "https://www.douyin.com/user/MS4wLjABAAAACHMeDWllnjGmJnDB1YGQyBiePsm6uDf7KI_utFsxFBd5-iy0ju-NoNHUv8zaVhKl", "借口带娃却在酒店私会，派出所调监控丈夫丑态彻底暴露", "7714147795950734634", "280", "家庭伦理加监控证据，制造侦查感。"),
        ("低调锋芒", "https://www.douyin.com/user/MS4wLjABAAAANq1Bg23yi0EFfdaSZE-ZkwQ8Wiivk1mdtOweNGSfTHGhZvhGDKfRgH0KIUwzqnJ9", "全桌都笑我是底层员工，李总却起身给……", "7714282469126664817", "167", "底层员工被嘲到亮身份，标准打脸模型。"),
        ("点众剧场", "https://www.douyin.com/user/MS4wLjABAAAAzwpiMnu9r6_i36y_STAJ9FmJUwk4fXIckDJj3fSctbhxUTZ1Cvud05MBo0k2kcnB", "江敛发现妻子出轨", "7604775118933380392", "18.9万", "官方剧场，完整剧集加演员/IP，靠版权和稳定更新。"),
        ("红果-热血剧场", "https://www.douyin.com/user/MS4wLjABAAAAB1iMH2BH5rh1QLZNUhxlYVft1raR4hyePa4KDMpbo-RIHrz7zMnWwHfEj2hkCuTL", "亲爸变养父", "7603653784551623963", "1.3万", "平台剧场，完整剧加正版分发，适合看渠道差异。"),
        ("西瑶短剧", "https://www.douyin.com/user/MS4wLjABAAAA1Zw5IEAIuJRfBN5Vq5WohQOynbz3w_70w5_xwAGBgis", "一朝身登乾坤顶", "7667014440600046863", "1.1万", "逆袭爽剧，标题直接给结果，封面给身份反差。"),
    ]),
    ("（四）合集与长剧号：一次看爽，靠时长和集数", [
        ("晚风说剧", "https://www.douyin.com/user/MS4wLjABAAAAbBnNhmSPeu-sWxVv9oIpLKwyU5LXq-ANmloQkxdhYOXVk4-q_g7xrNpPYtcoZ61Q", "《浮财照人心》（13:25 完整剧）", "7712659066220252470", "4128", "805 秒长剧，靠证据链和冷静复仇，不是大吼大叫。"),
        ("西瓜逆袭剧场", "https://www.douyin.com/user/MS4wLjABAAAAY0lt_G1ZYit6HKBZ-tqKzWAmMgf_5zkI_LgOUCHm0mSO3Nx45TGvga_EAL6spB94", "离婚那天我认回了亲生父亲", "7712664383431740713", "3775", "认亲加打脸双线，每次公开场合给一次身份压制。"),
        ("呼哈短剧", "https://www.douyin.com/user/MS4wLjABAAAAyEEX0uBJaVx4FD0lCxSNQPyBXd7Fp38nfHznvjB6LC4", "第二十集 老板想离婚，安排司机余风接近其妻，余风借机走向人生巅峰", "7660208346766658831", "2.6万", "分集连续，司机逆袭，靠集数钩子。"),
        ("情境剧场", "https://www.douyin.com/user/MS4wLjABAAAATq1c6NCnrGpfsU8idKugm0-dYtkN167Er1ZRjmpspOqNRDb8T-KWHhTszxoV_OiA", "功劳被夺还遭年龄歧视，转身离去拿捏公司命脉", "7643671653838261547", "6411", "职场不公加身份反转，强共鸣。"),
        ("甜蜜看剧", "https://www.douyin.com/user/MS4wLjABAAAAbrqewb_Iw5JjxIy-DTq_mr2QVKWRBJy4JQFOWLMvONYUSQjEbcl0FXoXR2R3CeX3", "#短剧推荐#满级食神在都市", "7714197772114693418", "1.0万", "同一剧多集切片，靠剧名和连续更新。"),
        ("九九剧社", "https://www.douyin.com/user/MS4wLjABAAAAv5DPYfmaFOVhDBLDGfzQWjJR18yP_Rv-pQyZpGnA_tp-iC54CwL8Aq2Xgc9F4-WR", "男友带我看的婚房竟是我的房", "7711305688047308075", "1447", "1 分 18 竖屏切片，靠单一场景冲突。"),
    ]),
    ("（五）漫剧与系列号：视觉风格先行", [
        ("汐汐", "https://www.douyin.com/user/MS4wLjABAAAAfyUi_tSQWI4WTA8ceAD14dPAHQlqO5L0bka-nQ0NHrIq3I3lbxc7tGhL4k_6uear", "星时相许 纯享55min，老粉从45min开始", "7714286413115026651", "9759", "55 分钟纯享，靠“一次看爽”和固定角色。"),
        ("知心短剧", "https://www.douyin.com/user/MS4wLjABAAAAPK9Q9H6yMMRXpu9aL8bbRzLaZxUdQBDd21q-N261WU9W5dVHE4a2IfiorLfnO3pa", "#漫剧推荐", "7656363608665787663", "7.9万", "漫剧推荐，靠选剧品味和视觉风格。"),
        ("柚柚漫", "https://www.douyin.com/user/MS4wLjABAAAAW46OjUMWzKOn7bT3VCppvMxgEQJiEHGjgDfouzwjJeivE5UwvHYJYhkaag214vPM", "青梅竹马的男友对我有重度依赖症N01-12，一次看过瘾", "7713788645848780086", "6963", "12 集连更，靠“一次看过瘾”的合集结构。"),
    ]),
]

scripts = [
    ("静儿说剧｜《小女孩总翻垃圾桶捡鸡叉骨》", "3:51", "7698729201364706041", "3.3万", [
        ("开头", "先给结果：“一次伸手养出个真冠军”，再倒叙烤鸡店老板和小女孩。"),
        ("建立善意", "鸡叉骨→悄悄加鸡腿→女孩退回鸡腿→回赠番茄。用“不贪”证明她值得被帮。"),
        ("第一次升级", "冬天女孩失踪，赤脚跑 5 公里，递存折说“救救我”。揭示赌父、病姥。"),
        ("第二次升级", "姥姥肺癌晚期、托孤、去世；葬礼刚结束，亲父后妈回来抢房。"),
        ("结尾", "停在最愤怒的“房产证呢”，切“左下角观看全集”。"),
    ], "情绪三段式：暖→惨→怒。每 30 秒加一个新事实，反派最后出场，CTA 放在情绪最高点。"),
    ("暮色解说｜《儿媳因公公不分房给她，竟停了他的续命套餐》", "4:16", "7611950591962533146", "2.3万", [
        ("开头", "“因为公公分家产不分给女人，下一秒取消 800 万救命钱”，一句话给完全片最大动作。"),
        ("建立不公", "年夜饭敬酒、宣布分房，其他儿媳都有，唯独三儿媳被一句“你工资高，不缺”带过。"),
        ("加压", "丈夫让她忍、嫂子嘲讽；她说出 832 万是卖掉父母唯一房产。"),
        ("反击", "医院拿出“唯一出资人/决策人”协议，终止治疗；公公吐血，家人威胁离婚。"),
        ("结尾", "她同意离婚，家门口一对多对峙，卡在下一步。"),
    ], "先给最狠动作，再解释为什么。用钱、房、协议把家庭冲突变成可验证的账，反转不靠巧合。"),
    ("可乐哥｜《太阳胎记认亲》", "2:35", "7700661055080418595", "1.4万", [
        ("开头", "父亲给新生儿画太阳记号，颜料洗不掉；20 年后儿子戴手套隐藏。"),
        ("悬念", "父亲在境外矿场看到奴隶手背同款胎记，意识到“我有两个儿子”。"),
        ("试探", "假儿子回家探口风，父亲用“小时候打过你”设套，假儿子答错。"),
        ("证据", "父亲假装转股份，让司机做指纹和 DNA：假儿子 0%，矿场青年 99.99%。"),
        ("结尾", "“叫上兄弟带上家伙，炸矿区接亲儿子”，从认亲升级到救人。"),
    ], "一个视觉母题贯穿全片；每次推理都有物证；结尾必须有一个行动，不只给结论。"),
    ("香姐影视｜《小乞丐替嫁，竟意外查出夫君身中剧毒》", "3:56", "7666666221648145593", "3897", [
        ("开头", "小乞丐偷馒头，新娘拍落又递糕，先让观众判断“她是好人”。"),
        ("误会", "小乞丐想救新娘逃婚，被打晕，醒来已成了替嫁新娘。"),
        ("宅斗", "病秧子新郎、宾客说“煞星”、老太太留下她；新郎醒来给她盘缠放她走。"),
        ("转类型", "她饿到破防吃八宝鸭，喜剧beat；随后把脉说“你不是病，是中毒”。"),
        ("结尾", "药是催命符，谁在下毒？切全集/下一集。"),
    ], "每 20 秒换一个类型：善缘→替嫁→宅斗→喜剧→悬疑，但主线“报恩”不变。"),
    ("德馨剧场｜《替身女友》", "3:47", "7712888438214642954", "23", [
        ("开头", "“当了 5 年替身女友，现在该把男朋友还给我了”，白月光回国。"),
        ("反套路", "女主不哭，算“让位费”：10 万加 40 万等于 50 万；卖表卖西装。"),
        ("目标", "“离 3000 万退休目标只差最后 200 万”，反复出现的数字钩子。"),
        ("升级", "5 周年手镯被白月光截胡，她转手卖 180 万，裴总补 200 万，达标。"),
        ("结尾", "白月光要她的房间改画室，她仍礼貌，三天后离职；切“限时解锁全集”。"),
    ], "把“被抛弃”改成“离职结算”。数字目标反复出现，既制造爽点，也制造喜剧。"),
    ("无恙｜《第3集｜你万万想不到的结局》", "1:30", "7713612559128478050", "5562", [
        ("开头", "父亲买肉给女儿做回锅肉，忘带钱；女主代付。"),
        ("关系误会", "父亲让她送菜回家、还 3000；她问“你是谁”，他把她认成女儿。"),
        ("反转", "家人出现：“爸他是谁”“别拿阿尔兹海默病当借口，你压根没病”“你就一个儿子，哪来的女儿”。"),
        ("结尾", "身份成谜，观众不知道谁在说谎。"),
    ], "90 秒单场景，靠“他是谁/她是谁”双重错认。疾病不是卖点，是信息差。"),
    ("晚风说剧｜《浮财照人心》", "13:25", "7712659066220252470", "4128", [
        ("开头", "两双拖鞋：妻子的粉色拖鞋，43 码男式拖鞋。丈夫不踹门，改智能锁密码，去车里睡。"),
        ("证据链", "车牌、保安、窗帘、临时密码、指纹记录、停车费、岳母一句“我连密码都不知道”。"),
        ("对峙", "8 点开门，岳父母、物业在场；小三躲衣柜；妻子反咬“非法拘禁”，丈夫亮开锁记录。"),
        ("二次反转", "录音揭示妻子和小三计划离婚；小三妻子到场；一把备用钥匙暴露。"),
        ("结尾", "离婚、财产、诉讼，留结果。"),
    ], "冷静复仇比大吼更适合长视频。每个道具都是证据，一场戏内完成审判。"),
    ("州州短剧｜《同学会前女友让我当司机》", "2:31", "7712753669392928019", "2499", [
        ("开头", "“听说你还在跑代驾，今晚给我开车，一晚几百”；“我们签 3000 万，你这种人一辈子见不到”。"),
        ("羞辱", "同学起哄、让他挪车、说不接单是摆架子。"),
        ("反击", "“以前挣钱不丢人，今天不接你的也不丢人。”"),
        ("旧账", "8600 借款/培训费，他拿出记录：“我总得把证据补上。”"),
        ("身份钩", "晴天资本创始人同名“周野”，结尾“同名不同命”，观众先懂。"),
    ], "同学会是最省成本的打脸场。每 20 秒一次羞辱，最后用名字揭身份。"),
    ("州州短剧｜《七周年旅行/三人游戏》", "2:39", "7712771956650691875", "2499", [
        ("开头", "女主迟到，男友和闺蜜已经拍完情侣写真：“是他该谢你。”"),
        ("边界", "闺蜜刷她的卡买东西；回忆里餐厅、旅行都被“替”她去。"),
        ("爆发", "“可这一次，我介意了。7 周年旅行取消。这场 3 人游戏，我不奉陪了。”"),
        ("煤气灯", "“你不会介意吧”“回头单独陪你”“我跟小川什么关系你最清楚”。"),
        ("结尾", "女主内心独白，情绪悬置。"),
    ], "三人行和边界感。用重复台词制造压迫，不用大反转也能留住。"),
    ("西瓜逆袭剧场｜《离婚那天我认回了亲生父亲》", "11:46", "7712664383431740713", "3775", [
        ("开头", "神秘人报信：“你走失 20 年的女儿在你公司上班，正被前夫和小三欺负。”"),
        ("认亲", "父亲冲去公司；儿子拦“她还不知道”；先解决眼前。"),
        ("打脸", "开除经理和小三，法务/监察查利益输送，公开给女儿撑腰。"),
        ("渐进", "不能直接认；赔偿卡“密码是你生日”；升职商务部经理；前夫和小三崩溃。"),
        ("结尾", "安排朋友做助理，反派找舅舅，父亲接她回家。"),
    ], "认亲和打脸双线。每次公开场合给一次身份压制，延迟认亲保悬念。"),
    ("陈荔枝儿｜《11月短剧总结，15部必看》", "3:56", "7713923863209707072", "1.0万", [
        ("开头", "“11 月短剧总结，15 部必看”，时间、数量、筛选承诺一次给全。"),
        ("结构", "前 7 部 AI 漫剧，逐部“剧名+类型+一句评价+适合谁”；后 5 部真人剧；最后 5 部下饭/甜剧。"),
        ("语言", "“太顶了”“巨牛”“一股清流”“真的很冷”，强主观，像朋友安利。"),
        ("结尾", "“12 月见”，固定月度栏目。"),
    ], "盘点号卖的是选剧服务。分类加人群标签，一部一句评价，固定栏目化。"),
]

xml = []
xml.append('<title>实际推剧账号与脚本拆解｜28 个样本、11 条逐条分析</title>')
xml.append('''<callout emoji="💡" background-color="light-blue" border-color="blue">
<p><b>核心发现：</b>真正在推剧的账号，不靠讲道理，靠“3 秒给结果、30 秒给不公、60 秒给反击、结尾留证据”。教程号教流程，推剧号卖的是“下一集还想看”。</p>
<ul>
<li><b>五种形态：</b>单集强钩子、连续剧卡点、合集纯享、盘点推荐、剧场分发；前三种最值得先拆。</li>
<li><b>脚本共性：</b>先给最大冲突或结果，再补人物关系；每 20–30 秒加一个新事实；结尾停在证据、身份或选择上。</li>
<li><b>对 DramaClip：</b>高光不是画面高光，是“冲突句、证据句、反转句”；产品要能识别这三类句子，而不是只切热闹片段。</li>
</ul>
</callout>''')
xml.append('<p>这份清单来自 2026 年 12 月 2 日抖音公开搜索：8 组关键词、每组前 15 条视频，筛掉教程、教学、收学员、授权、投流类内容，只留实际发推剧作品的账号。28 个账号按内容形态分组；其中 11 条作品做了 ASR 逐条拆解，其余只依据标题和页面可见信息，不冒充逐字稿。</p>')

xml.append('<h2>一、28 个账号样本</h2>')
xml.append('<p>账号名可点进主页，代表作品可点开视频。点赞数是页面显示，只用于判断内容热度，不代表账号全部作品水平；部分作品标题只带话题，表格用内容概括标注。</p>')

for title, rows in groups:
    xml.append(f'<h3>{escape(title)}</h3>')
    xml.append('<table>')
    xml.append('<colgroup><col width="105"/><col width="275"/><col width="65"/><col width="275"/></colgroup>')
    xml.append('<thead><tr><th background-color="light-gray"><p>账号</p></th><th background-color="light-gray"><p>代表作品</p></th><th background-color="light-gray"><p>点赞</p></th><th background-color="light-gray"><p>可复用点</p></th></tr></thead>')
    xml.append('<tbody>')
    for name, profile, work, vid, likes, takeaway in rows:
        work_url = f"https://www.douyin.com/video/{vid}"
        xml.append('<tr>')
        xml.append(f'<td><p><a href="{profile}"><b>{escape(name)}</b></a></p></td>')
        xml.append(f'<td><p><a href="{work_url}">{escape(work)}</a></p></td>')
        xml.append(f'<td><p>{escape(likes)}</p></td>')
        xml.append(f'<td><p>{escape(takeaway)}</p></td>')
        xml.append('</tr>')
    xml.append('</tbody></table>')

xml.append('<h2>二、11 条脚本逐条拆解</h2>')
xml.append('<p>下面按“开头—推进—升级—结尾”拆，不逐字复述全片。ASR 为机器转写，专有名词可能有误；结构判断按语义整理，引用台词只保留能说明方法的短句。</p>')

for title, duration, vid, likes, beats, takeaway in scripts:
    xml.append(f'<h3>{escape(title)}</h3>')
    url = f"https://www.douyin.com/video/{vid}"
    xml.append(f'<p><b>数据：</b>{escape(duration)}｜{escape(likes)} 赞｜<a href="{url}">打开作品</a></p>')
    xml.append('<ul>')
    for label, text in beats:
        xml.append(f'<li><b>{escape(label)}：</b>{escape(text)}</li>')
    xml.append('</ul>')
    xml.append(f'<p><b>可复用点：</b>{escape(takeaway)}</p>')

xml.append('<h2>三、五种账号的内容方案</h2>')
xml.append('<ol>')
xml.append('<li><b>单集强钩子号（1–3 分钟）。</b>一集只打一个极端事件：分房不公、替嫁中毒、同学会羞辱、离婚认父。开头先给结果或最大动作，30 秒内完成人物关系，60 秒给第一次反击，结尾停在“证据还没亮完”。适合抖音、视频号、小红书视频。</li>')
xml.append('<li><b>连续剧卡点号（3–15 分钟一集）。</b>每集解决一个证据或身份问题，结尾卡在“认亲、揭穿、选择”。无恙、州州、呼哈都是这个模型。关键是每集有一个新事实，不能只靠上集回忆。</li>')
xml.append('<li><b>合集纯享号（30–60 分钟）。</b>标题直接给时长、集数、纯享/无删减；前 10 秒给剧名、人物关系、最大看点；中段保留 3–5 个高光段落，但因果不能断。汐汐、甜蜜看剧、九九剧社分别对应 55 分钟、多集切片、1 分钟切片。</li>')
xml.append('<li><b>盘点推荐号（3–10 分钟）。</b>按月/按类型/按人群做榜单；一部一句评价，必须回答“适合谁看”。陈荔枝儿的 15 部清单、甜玺的年度盘点，卖的都是选剧服务，不是剧情本身。</li>')
xml.append('<li><b>剧场/版权号（完整剧集）。</b>点众、红果、呼哈这类账号靠完整剧、演员/IP、稳定更新和正版分发。内容上不追求单条爆点，追求“看完这一集还有下一集”。</li>')
xml.append('</ol>')

xml.append('<h2>四、四套可直接套用的脚本模板</h2>')
xml.append('<h3>模板 A｜单集强钩子（示例节奏，时长由冲突弧决定）</h3>')
xml.append('<ol>')
xml.append('<li><b>0–3 秒：</b>“她为这个家垫了 800 万，分房时却没有她的名字。”先给结果，不介绍背景。</li>')
xml.append('<li><b>3–10 秒：</b>补关系：谁付出、谁得利、谁装傻。用一句台词完成，不用旁白。</li>')
xml.append('<li><b>10–30 秒：</b>加一次公开羞辱或证据被无视，让观众替主角憋屈。</li>')
xml.append('<li><b>30–50 秒：</b>主角做一个极端但合理的动作：停治疗、撤资、亮身份、报警、取消婚礼。</li>')
xml.append('<li><b>50–60 秒：</b>不解决问题，停在“还有一份证据没亮”或“下一集她会怎么选”。</li>')
xml.append('</ol>')
xml.append('<h3>模板 B｜连续剧追更（示例节奏，长度跟原集和故事走）</h3>')
xml.append('<ol>')
xml.append('<li><b>开头 5 秒：</b>上集结果一句带过，立刻给新冲突，不重复前情。</li>')
xml.append('<li><b>前 1 分钟：</b>关系升级：从夫妻矛盾升级到家族、公司、身份；让对手先赢一次。</li>')
xml.append('<li><b>中段 2 分钟：</b>主角收集一个物证：录音、指纹、转账、监控、胎记、钥匙。</li>')
xml.append('<li><b>后 1 分钟：</b>公开场合亮证据，完成一次打脸；但留下一个更大的问题。</li>')
xml.append('<li><b>结尾 10 秒：</b>下一集钩子：认亲、开除、离婚、救子、开庭，给明确动作。</li>')
xml.append('</ol>')
xml.append('<h3>模板 C｜合集纯享（示例节奏，长度由故事决定）</h3>')
xml.append('<ol>')
xml.append('<li><b>0–10 秒：</b>剧名＋集数＋时长＋最大看点：“60 分钟纯享，前 10 分钟就反转三次”。</li>')
xml.append('<li><b>10–60 秒：</b>人物关系图用口播讲清：谁欠谁、谁骗谁、谁要抢什么。</li>')
xml.append('<li><b>1–8 分钟：</b>保留 3–5 个高光段落，每段解决一个因果；过场用一句解说带过。</li>')
xml.append('<li><b>8–10 分钟：</b>给结局或半季收束，留下下一季/下一部。</li>')
xml.append('</ol>')
xml.append('<h3>模板 D｜5 分钟月度盘点</h3>')
xml.append('<ol>')
xml.append('<li><b>0–5 秒：</b>“11 月 15 部必看，先收藏，不然月底找不到。”</li>')
xml.append('<li><b>每部 15–20 秒：</b>剧名＋类型＋一句好看在哪＋适合谁；不要复述剧情。</li>')
xml.append('<li><b>分组：</b>AI 漫剧、真人爽剧、下饭甜剧，每组 5 部，降低理解成本。</li>')
xml.append('<li><b>结尾：</b>“你心中的第一名是谁？12 月继续盘。”把评论变成下一期选题。</li>')
xml.append('</ol>')

xml.append('<h2>五、对 DramaClip 的 5 个直接启发</h2>')
xml.append('<ol>')
xml.append('<li><b>重新定义“高光”。</b>这些脚本的高光不是画面最热闹，而是“冲突句、证据句、反转句”。高光提取要优先识别台词中的“凭什么”“证据在这”“你给我等着”，而不是只按画面变化切。</li>')
xml.append('<li><b>做三种叙事任务，不是三个时长档。</b>同一部剧可以出拉新、追更、留存三版；产品只锁任务、素材范围和结尾类型，时长由素材和成片效果决定，不预设 60 秒/3 分钟/合集。</li>')
xml.append('<li><b>把人物关系当第一资产。</b>所有高赞脚本都在前 30 秒讲清“谁欠谁、谁骗谁、谁抢谁”。产品里的角色、关系、动机，比场景和画风更决定完播。</li>')
xml.append('<li><b>证据链可以模板化。</b>胎记、拖鞋、指纹、转账、监控、钥匙，都是“可拍出来的证据”。DramaClip 可以把“证据道具”做成脚本字段，规划时自动提醒埋点。</li>')
xml.append('<li><b>账号矩阵按内容形态分。</b>品牌号讲产品，解说号讲剧，切片号做分发，盘点号做选剧；不要用一个账号同时讲产品、教程和剧情。</li>')
xml.append('</ol>')

xml.append('<h2>六、研究边界</h2>')
xml.append('<ul>')
xml.append('<li><b>样本边界：</b>28 个账号来自 8 组关键词的前 15 条结果，不是抖音全量；点赞和发布时间会继续变化。</li>')
xml.append('<li><b>脚本边界：</b>11 条作品做了 ASR，其余 17 个账号只依据标题、话题和页面可见信息，不能当作逐字稿。</li>')
xml.append('<li><b>内容边界：</b>部分视频因版权方设置无法解析；ASR 可能有错字、漏句，引用台词只保留方法相关的短句。</li>')
xml.append('<li><b>合规边界：</b>这份文档只研究内容结构和表达方法，不提供授权、版权、搬运或投流建议；实际发布以平台规则和版权合同为准。</li>')
xml.append('</ul>')
xml.append('<p><b>下一步最值得做的：</b>把这 11 条拆解成“钩子句库、证据道具库、结尾卡点库”，再用 DramaClip 对同一部剧生成 3 个版本，做一轮完播和追更对比。不是继续收集更多账号，而是把已有样本变成可测试的模板。</p>')

APPEND = Path(r"D:\PersonProjects\DramaClip\docs\research\append-three-libraries.xml")
xml.append(APPEND.read_text(encoding="utf-8"))

OUT.write_text("\n".join(xml), encoding="utf-8")
print(f"WROTE {OUT} accounts={sum(len(r) for _, r in groups)} scripts={len(scripts)}")
