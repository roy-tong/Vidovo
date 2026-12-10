# 按任务选事件，保留画面受限的高光

| 场景 | 首批标注类型 |
| --- | --- |
| 运动 | 跳跃、过弯、落地、超越、完赛 |
| 家庭 | 互动、第一次、拥抱、反应 |
| 旅行 | 景观揭示、到达、探索、当地细节 |
| 宠物 | 玩耍、意外动作、互动、反应 |
| 社交 | 互动、庆祝、群体反应、登场 |
| 表演赛事 | 登场、高潮、结束、掌声 |
| 第一视角 | 过弯、地形变化、障碍、景观揭示、到达 |

同一事件可录入前兆、发展、高潮、反应、收束五个区间。区间可缺省，已知阶段按时间排列在事件边界内。只有素材上能够定位的阶段才标注。事件的类型、来源、置信度、主体和可呈现性独立保存。

评分采用八维 0–5 分。下表是实现中的初始权重，合计 100。缺少音频评分时，其余权重按比例重算。

| 场景 | 任务相关 | 动作变化 | 情绪互动 | 视觉可读 | 独特性 | 叙事完整 | 音频证据 | 素材质量 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 运动 | 20 | 24 | 5 | 15 | 12 | 15 | 3 | 6 |
| 家庭 | 20 | 8 | 25 | 12 | 10 | 14 | 5 | 6 |
| 旅行 | 18 | 9 | 6 | 17 | 20 | 18 | 3 | 9 |
| 宠物 | 20 | 18 | 18 | 13 | 14 | 10 | 2 | 5 |
| 社交 | 19 | 8 | 23 | 12 | 10 | 14 | 9 | 5 |
| 表演赛事 | 18 | 17 | 12 | 13 | 10 | 14 | 10 | 6 |
| 第一视角 | 21 | 17 | 5 | 16 | 10 | 21 | 3 | 7 |

S 从 85 分起，A 从 70 分起，B 从 55 分起，C 保留候选记录。无法呈现、偏离明确任务、时长不足或低于阈值的事件记录原因。全量高光任务保留符合条件的 A/B/S 事件，仍遵守用户时长和明确的镜头数。精选任务仅自动保留 A/S。视觉、IMU、音频能量是候选线索。提供事件标注时，这些线索与语义事件分别记账。

通过 `vidovo editorial-schema input` 查看输入。标注必须绑定球面素材 SHA-256。单文件用文件名主干作为素材 ID，RAW 目录用素材登记表中的素材 ID。人工、模型和合成标注以不同来源值入账。

一个旅行揭示事件的最小示例。时间单位为纳秒，证据引用指向本地标注记录。

```json
{
  "schema": "org.ovolab.vidovo.editorial-input/1",
  "provenance": "local-review",
  "source_kind": "HUMAN",
  "assets": [
    {
      "asset_id": "sphere",
      "sphere_sha256": "<替换为球面视频的 64 位 SHA-256>",
      "events": [
        {
          "event_id": "view-opening",
          "scene": "travel",
          "event_type": "scenery_reveal",
          "source_range_ns": [0, 5000000000],
          "phases": {"peak": [2000000000, 3500000000]},
          "dimensions": {
            "goal_relevance": 5, "action_change": 4, "emotion_interaction": 2,
            "visual_readability": 5, "uniqueness": 4, "narrative_completeness": 4,
            "source_quality": 4
          },
          "confidence": 0.9,
          "renderability": "VIABLE",
          "viewport_start_direction_xyz": [0, 0, 1],
          "viewport_end_direction_xyz": [1, 0, 1],
          "evidence_refs": ["review-notes.md#view-opening"]
        }
      ]
    }
  ]
}
```
