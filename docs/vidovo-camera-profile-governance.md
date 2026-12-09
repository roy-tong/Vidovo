# Vidovo 镜头偏好画像治理

日期：2026-12-09  
状态：v1.7.0 工程候选  
适用对象：`learn-camera`、`camera-profiles`、`camera-profile`、`edit --camera-profile`

## 1. 定位

镜头偏好画像是一个**具名、本地、可删除**的偏好记录：

- 它来自用户已经交付并审核过的 edit job；
- 它只记录被人工选中且 `HUMAN_VERIFIED` 的镜头动作；
- 它是默认建议，不是质量判决、身份标识或训练样本；
- 当前任务的显式 `camera_action` 永远优先于画像。

## 2. 生成条件

`learn-camera` 必须同时满足：

1. 提供具名 `--owner`；
2. 至少两个不同的 edit job；
3. 每个 job 都是 `DELIVERED` 且 `stage_refs.reviewed=true`；
4. 只统计 `selected=true` 且 `plan.status=HUMAN_VERIFIED` 的方案；
5. 一个 job 只有在它的所有已选人工确认方案共享同一动作时才投一票；
6. 同一动作至少 2 票，且严格领先其他动作，才输出 `camera_action`；否则输出 `null`。

`learn-camera --save NAME` 是唯一的画像创建/更新入口；`camera-profile NAME --delete` 是唯一的删除入口。保存前会再次校验 `owner`、动作和来源 job。已存在同名画像时必须显式 `--force` 才能覆盖。

## 3. 存储

- 默认：`~/.vidovo/camera-profiles.json`
- 可用 `VIDOVO_HOME` 改到其他本地目录。
- 目录权限 `0700`，文件权限 `0600`（POSIX）。
- 不写入 Job workspace，不上传云端，不进入 Git 仓库。
- 画像文件只包含：`schema`、`name`、`owner`、`camera_action`、`examples`、`source_jobs`、`created_at`、`updated_at`。
- `examples` 仅保存 job ID 和动作，不保存素材、帧、人脸或原始媒体。

## 4. 读取、覆盖与删除

```bash
vidovo camera-profiles                 # 列出所有画像
vidovo camera-profile NAME             # 读取一个画像
vidovo camera-profile NAME --delete    # 删除一个画像
vidovo edit SOURCE --camera-profile NAME
vidovo edit SOURCE --camera-profile ./profile.json
```

- `camera-profiles` 只返回 owner、动作、创建/更新时间与存储路径。
- 删除立即从本地 JSON 移除；没有云端副本或延迟删除队列。
- 删除后，新任务不会自动重建画像；必须重新执行显式 `learn-camera --save`。
- 保留期限：不自动过期；由 owner 删除或覆盖。

## 5. 与 DATA-001 的边界

`DATA-001` 当前是 `NOT_RELEASED`。镜头偏好画像**不**构成 DATA-001 的授权：

- 不把画像用于模型训练、微调、评测集或跨用户推荐；
- 不把未选候选自动当作负样本；
- 不把画像上传到云端或族级共享层；
- 不把画像等同于用户对素材、身份或商业数据的授权；
- 如需把画像用于训练或跨设备同步，必须另立授权、撤回、删除、保留期限和访问控制方案。

## 6. 失败与降级

- 少于两个已审核 job、没有稳定动作、画像不存在或 JSON 损坏时，命令返回明确错误，不生成空画像。
- `edit --camera-profile` 解析失败时不提交任务。
- 画像存在但当前任务显式指定了其他动作时，使用当前任务动作，并在任务偏好中保留画像 owner 供审计。
- 画像功能不可用时，默认动作仍是 `Follow`；不得把缺失画像写成已学习或已个性化。
