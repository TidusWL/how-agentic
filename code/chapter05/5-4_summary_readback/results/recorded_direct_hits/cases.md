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

### annotated_originals：completed（采用 original 记录）
公开回答：{"answer": "McGee's bar serves stout and light beers; a lager beer is also mentioned in connection with it.", "evidence": ["D21:15", "D21:17", "D23:3"]}
词项 F1：0.3076923076923077，不代表语义正确率。
尝试 original：completed；实际请求 True；返回总 token 1480。

本题次实际请求 5 次；已返回总 token 8313；0 次用量未知。共享草稿只计一次。
参考答案与标注来源只用于分析；实际输入以 report.json 中 actual_request 为准。

## 关闭相邻扩展后的新输入

conv-47-q45 / 1：选入 ['D21:15', 'D21:18', 'D23:3', 'D29:10']；覆盖 {'annotated_evidence_ids': ['D21:15', 'D21:17', 'D23:3'], 'covered_ids': ['D21:15', 'D23:3'], 'recall': 0.6666666666666666, 'complete': False}；答案状态 not_run_for_this_input。
上述四条件回答属于原输入。新输入不同，就没有对应实测答案；不能把旧回答移过来。

