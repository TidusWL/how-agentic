## conv-47-q45 / 第 1 次
What kind of beer does McGee's bar serve?
回答前分组：needs_original。完整四条件：True。

### summary_only：completed（采用 original 记录）
公开回答：{"answer": null, "evidence": []}
词项 F1：0.0，不代表语义正确率。
尝试 original：completed；实际请求 True；返回总 token 1247。

### planner：completed（采用 original 记录）
草稿与查询：{"draft": {"answer": null, "evidence": []}, "queries": ["McGee's bar beer", "McGee's Pub drinks served"]}
尝试 original：completed；实际请求 True；返回总 token 1256。

### self_check：completed（采用 original 记录）
公开回答：{"answer": null, "evidence": []}
词项 F1：0.0，不代表语义正确率。
尝试 original：completed；实际请求 True；返回总 token 1258。

### readback：completed（采用 original 记录）
公开回答：{"answer": "McGee's bar serves stout, light beers, and lager.", "evidence": ["D21:15", "D21:17", "D23:3"]}
词项 F1：0.4444444444444444，不代表语义正确率。
尝试 original：completed；实际请求 True；返回总 token 3072。
查询命中：[{"query": "McGee's bar beer", "hits": [{"id": "D23:3", "score": 12.785567255288331}, {"id": "D29:10", "score": 11.14480173608827}, {"id": "D21:18", "score": 5.939067912053449}]}, {"query": "McGee's Pub drinks served", "hits": [{"id": "D21:18", "score": 12.571792198578784}, {"id": "D21:15", "score": 11.3293317569888}, {"id": "D29:10", "score": 5.572400868044135}]}]
相邻扩展带入：D21:14, D21:16, D21:17, D21:19, D23:2, D23:4, D29:9, D29:11
实际装入：D21:14, D21:15, D21:16, D21:17, D21:18, D21:19, D23:2, D23:3, D23:4, D29:9, D29:10, D29:11
首次预算排除：null
标注来源覆盖（评价侧）：{"annotated_evidence_ids": ["D21:15", "D21:17", "D23:3"], "covered_ids": ["D21:15", "D21:17", "D23:3"], "recall": 1.0, "complete": true}

> D21:14 / 9:18 pm on 26 August, 2022 / John: I don't mind meeting up, but why Starbucks? Maybe we can have a beer somewhere?

> D21:15 / 9:18 pm on 26 August, 2022 / James: Well, how about we go to McGee's pub then? I heard they serve a great stout there!

> D21:16 / 9:18 pm on 26 August, 2022 / John: Great idea, except I don't like dark beer. Maybe there's something else there?

> D21:17 / 9:18 pm on 26 August, 2022 / James: Of course, there are also light beers!

> D21:18 / 9:18 pm on 26 August, 2022 / John: Great, then I agree! See you tomorrow at McGee's Pub!

> D21:19 / 9:18 pm on 26 August, 2022 / James: See you John, bye!

> D23:2 / 9:23 pm on 4 September, 2022 / John: Hey James, this is great news! Where else have you been besides the theater? My parents just started learning coding from me - it's been a learning experience, but I'm glad to help them out. It binds us a little closer. Look at this photo, this is my father coding his own program for the first time.
 
> Image caption: a photography of a man sitting at a desk with a computer

> D23:3 / 9:23 pm on 4 September, 2022 / James: That's great, John! Looks like he's having a good time in the pic. Samantha and I were also at McGee's bar. It turned out that she loves a good lager beer. She and I have so much in common!

> D23:4 / 9:23 pm on 4 September, 2022 / John: I'm glad you finally found someone other than dogs that brings you joy. Well done, you will succeed!

> D29:9 / 12:37 am on 31 October, 2022 / John: Wow, that's a really big decision! I hope you both have weighed the pros and cons. Where are you going to live?

> D29:10 / 12:37 am on 31 October, 2022 / James: Of course, this was a mutual and informed decision. We rented an apartment not far from McGee's bar.

> D29:11 / 12:37 am on 31 October, 2022 / John: You love spending time together in this bar, don't you?

### annotated_originals：completed（采用 original 记录）
公开回答：{"answer": "McGee's bar serves stout and light beers; a lager beer is also mentioned in connection with it.", "evidence": ["D21:15", "D21:17", "D23:3"]}
词项 F1：0.3076923076923077，不代表语义正确率。
尝试 original：completed；实际请求 True；返回总 token 1480。

本题次实际请求 5 次；已返回总 token 8313；0 次用量未知。共享草稿只计一次。
参考答案与标注来源只用于分析；实际输入以 report.json 中 actual_request 为准。
