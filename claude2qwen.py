#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Claude to Qwen Studio Chat Exporter / Converter (claude2qwen)

将 Claude 导出的聊天记录（ZIP 压缩包或 conversations.json）转换为 Qwen Studio 兼容的导入格式。

模式说明 (--mode):
- 树形分支模式 (tree, 默认):
    严格按照 Claude 的 parent_message_uuid 构建多叉树拓扑。
    在 Qwen 界面中，多次编辑/重试的节点会显示为「< 1/N > 版本切换器」。
    在后续追问时，仅携带当前激活分支的上下文，最节省 Token。

- 平铺连续展示 (linear):
    将所有提问和回答按时间线平铺为连续的多轮对话（Turn 1 -> Turn 2 -> ...），
    所有内容完整直接展示在聊天界面中，不折叠进版本切换器里。

- 分支拆分模式 (split):
    自动寻找所有的叶子节点分支，将每一条独立的分支路径拆分成一个单独完整的对话
    （例如「标题 (分支 1)」、「标题 (分支 2)」），既保留独立性又完全展开。

使用方法:
    # 默认树形分支模式（推荐，节省 Token）:
    python claude2qwen.py

    # 平铺展开模式（所有历史版本完整向下铺开）:
    python claude2qwen.py --mode linear

    # 分支拆分模式（将各个修改分支拆分为独立对话）:
    python claude2qwen.py --mode split

    # 自定义输入输出:
    python claude2qwen.py -i conversations-000.zip -o chat-export-claude.json
"""

import os
import sys
import json
import glob
import uuid
import zipfile
import argparse
import datetime
from typing import List, Dict, Any, Optional, Tuple, Set


def parse_iso_timestamp(iso_str: Optional[str]) -> int:
    """将 ISO 8601 时间字符串解析为 Unix 时间戳（秒）"""
    if not iso_str:
        return int(datetime.datetime.now().timestamp())
    try:
        iso_clean = iso_str.replace('Z', '+00:00')
        dt = datetime.datetime.fromisoformat(iso_clean)
        return int(dt.timestamp())
    except Exception:
        return int(datetime.datetime.now().timestamp())


def parse_iso_timestamp_ms(iso_str: Optional[str]) -> int:
    """将 ISO 8601 时间字符串解析为 Unix 时间戳（毫秒）"""
    if not iso_str:
        return int(datetime.datetime.now().timestamp() * 1000)
    try:
        iso_clean = iso_str.replace('Z', '+00:00')
        dt = datetime.datetime.fromisoformat(iso_clean)
        return int(dt.timestamp() * 1000)
    except Exception:
        return int(datetime.datetime.now().timestamp() * 1000)


def extract_user_id_from_qwen_file(qwen_path: str) -> Optional[str]:
    """尝试从现有的 Qwen Studio 导出文件中提取 user_id"""
    try:
        with open(qwen_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
            if isinstance(data, dict):
                items = data.get('data')
                if isinstance(items, list) and len(items) > 0:
                    uid = items[0].get('user_id')
                    if uid:
                        return uid
            elif isinstance(data, list) and len(data) > 0:
                uid = data[0].get('user_id')
                if uid:
                    return uid
    except Exception:
        pass
    return None


class Claude2QwenConverter:
    """Claude 导出数据至 Qwen Studio 格式的转换器"""

    def __init__(
        self,
        user_id: Optional[str] = None,
        default_model: str = "qwen3.8-max",
        default_model_name: str = "Qwen3.8-Max",
        mode: str = "tree"
    ):
        self.user_id = user_id or str(uuid.uuid4())
        self.default_model = default_model
        self.default_model_name = default_model_name
        self.mode = mode.lower()  # 'tree', 'linear', 'split'

    def load_claude_conversations(self, input_path: str) -> List[Dict[str, Any]]:
        """从 ZIP 压缩包或 JSON 文件中读取 Claude 对话数据"""
        if not os.path.exists(input_path):
            raise FileNotFoundError(f"找不到输入文件: {input_path}")

        if zipfile.is_zipfile(input_path):
            with zipfile.ZipFile(input_path, 'r') as z:
                namelist = z.namelist()
                target_file = None
                for name in namelist:
                    if os.path.basename(name) == 'conversations.json':
                        target_file = name
                        break
                if not target_file:
                    for name in namelist:
                        if name.endswith('.json'):
                            target_file = name
                            break
                if not target_file:
                    raise ValueError(f"在 ZIP 文件 {input_path} 中未找到 conversations.json")

                raw_bytes = z.read(target_file)
                data = json.loads(raw_bytes.decode('utf-8'))
                if isinstance(data, list):
                    return data
                elif isinstance(data, dict) and 'conversations' in data:
                    return data['conversations']
                else:
                    return [data]
        else:
            with open(input_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
                if isinstance(data, list):
                    return data
                elif isinstance(data, dict) and 'conversations' in data:
                    return data['conversations']
                else:
                    return [data]

    def _convert_message_payload(
        self,
        raw_msg: Dict[str, Any],
        msg_id: str,
        parent_id: Optional[str],
        children_ids: List[str]
    ) -> Dict[str, Any]:
        """将单条 Claude 消息转换为 Qwen Studio 消息结构体"""
        sender = raw_msg.get('sender')
        role = "user" if sender == "human" else "assistant"
        m_created_at = parse_iso_timestamp(raw_msg.get('created_at'))

        raw_content = raw_msg.get('content', [])
        raw_text = raw_msg.get('text') or ""

        if role == "user":
            user_text = raw_text
            if not user_text and isinstance(raw_content, list):
                texts = [
                    b.get('text', '') for b in raw_content
                    if isinstance(b, dict) and b.get('type') == 'text'
                ]
                user_text = "".join(texts)

            user_files = []
            for f in raw_msg.get('files', []) or []:
                f_uuid = f.get('file_uuid') or str(uuid.uuid4())
                f_name = f.get('file_name') or "attachment"
                is_img = any(
                    f_name.lower().endswith(ext)
                    for ext in ('.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp', '.svg')
                )
                mime = "image/png" if is_img else "application/octet-stream"
                user_files.append({
                    "id": f_uuid,
                    "name": f_name,
                    "file_type": mime,
                    "type": "image" if is_img else "file",
                    "file_class": "vision" if is_img else "document",
                    "size": 0,
                    "url": "",
                    "file": {
                        "id": f_uuid,
                        "name": f_name,
                        "filename": f_name,
                        "size": 0,
                        "type": mime
                    },
                    "progress": 100,
                    "status": "uploaded"
                })

            return {
                "id": msg_id,
                "role": "user",
                "content": user_text,
                "models": [self.default_model],
                "chat_type": "t2t",
                "sub_chat_type": "t2t",
                "edited": False,
                "error": None,
                "extra": {
                    "meta": {
                        "subChatType": "t2t"
                    }
                },
                "feature_config": {
                    "thinking_enabled": False,
                    "output_schema": "phase",
                    "instructions": None,
                    "research_mode": "normal",
                    "auto_thinking": False,
                    "thinking_mode": "Fast",
                    "auto_search": True
                },
                "parentId": parent_id,
                "turn_id": None,
                "childrenIds": children_ids,
                "files": user_files,
                "timestamp": m_created_at
            }
        else:
            thinking_texts: List[str] = []
            answer_texts: List[str] = []
            content_list: List[Dict[str, Any]] = []
            has_thinking = False

            if isinstance(raw_content, list) and len(raw_content) > 0:
                for block in raw_content:
                    if not isinstance(block, dict):
                        continue
                    b_type = block.get('type')

                    if b_type == 'thinking':
                        has_thinking = True
                        t_text = block.get('thinking') or ""
                        thinking_texts.append(t_text)
                        extra_data = None
                        if block.get('summaries'):
                            extra_data = {
                                "summary_title": {
                                    "content": [
                                        s.get('summary', '') for s in block.get('summaries', [])
                                        if isinstance(s, dict) and s.get('summary')
                                    ]
                                }
                            }
                        content_list.append({
                            "content": t_text,
                            "phase": "think",
                            "status": "finished",
                            "extra": extra_data,
                            "role": "assistant",
                            "response_id": msg_id,
                            "usage": {
                                "output_tokens_details": {
                                    "reasoning_tokens": max(1, len(t_text) // 4)
                                }
                            },
                            "timestamp": m_created_at
                        })

                    elif b_type == 'tool_use':
                        t_name = block.get('name')
                        t_input = block.get('input', {})
                        query = t_input.get('query', '') if isinstance(t_input, dict) else str(t_input)
                        content_list.append({
                            "content": "",
                            "phase": "web_search",
                            "status": "finished",
                            "extra": {
                                "display_position": "answer",
                                "web_search_info": [
                                    {
                                        "title": query or "联网搜索",
                                        "url": "",
                                        "snippet": f"查询: {query}",
                                        "hostname": ""
                                    }
                                ]
                            },
                            "role": "assistant",
                            "response_id": msg_id,
                            "timestamp": m_created_at
                        })

                    elif b_type == 'text':
                        a_text = block.get('text') or ""
                        answer_texts.append(a_text)
                        content_list.append({
                            "content": a_text,
                            "phase": "answer",
                            "status": "finished",
                            "extra": None,
                            "role": "assistant",
                            "response_id": msg_id,
                            "usage": {
                                "output_tokens": max(1, len(a_text) // 4)
                            },
                            "timestamp": m_created_at
                        })

            if not answer_texts and raw_text:
                answer_texts.append(raw_text)
                content_list.append({
                    "content": raw_text,
                    "phase": "answer",
                    "status": "finished",
                    "extra": None,
                    "role": "assistant",
                    "response_id": msg_id,
                    "usage": {
                        "output_tokens": max(1, len(raw_text) // 4)
                    },
                    "timestamp": m_created_at
                })

            full_answer = "".join(answer_texts)
            full_thinking = "\n".join(thinking_texts) if thinking_texts else None

            if not any(c.get('phase') == 'answer' for c in content_list):
                content_list.append({
                    "content": full_answer,
                    "phase": "answer",
                    "status": "finished",
                    "extra": None,
                    "role": "assistant",
                    "response_id": msg_id,
                    "timestamp": m_created_at
                })

            return {
                "role": "assistant",
                "content": full_answer,
                "reasoning_content": full_thinking,
                "chat_type": "t2t",
                "sub_chat_type": "t2t",
                "model": self.default_model,
                "modelName": self.default_model_name,
                "modelIdx": 0,
                "id": msg_id,
                "parentId": parent_id,
                "childrenIds": children_ids,
                "feature_config": {
                    "thinking_enabled": has_thinking,
                    "output_schema": "phase",
                    "instructions": None,
                    "research_mode": "normal",
                    "auto_thinking": has_thinking,
                    "thinking_mode": "Auto" if has_thinking else "Fast",
                    "auto_search": True
                },
                "content_list": content_list,
                "is_stop": False,
                "edited": False,
                "error": None,
                "meta": {},
                "extra": {
                    "meta": {
                        "subChatType": "t2t"
                    }
                },
                "feedbackId": None,
                "turn_id": None,
                "annotation": None,
                "done": True,
                "info": None,
                "timestamp": m_created_at
            }

    def _convert_linear(self, conv: Dict[str, Any]) -> Dict[str, Any]:
        """线性平铺转换：将所有消息依序链接为一条连续对话，完整展示全部内容"""
        conv_id = conv.get('uuid') or str(uuid.uuid4())
        title = conv.get('name') or "未命名对话"
        created_at = parse_iso_timestamp(conv.get('created_at'))
        updated_at = parse_iso_timestamp(conv.get('updated_at'))
        created_at_ms = parse_iso_timestamp_ms(conv.get('created_at'))

        raw_messages = conv.get('chat_messages', [])
        if not raw_messages:
            raw_messages = []

        qwen_messages: Dict[str, Dict[str, Any]] = {}
        ordered_msgs: List[Dict[str, Any]] = []

        msg_ids = [m.get('uuid') or str(uuid.uuid4()) for m in raw_messages]
        for i, m in enumerate(raw_messages):
            mid = msg_ids[i]
            parent_id = msg_ids[i - 1] if i > 0 else None
            children_ids = [msg_ids[i + 1]] if i + 1 < len(msg_ids) else []

            qwen_msg = self._convert_message_payload(m, mid, parent_id, children_ids)
            qwen_messages[mid] = qwen_msg
            ordered_msgs.append(qwen_msg)

        current_id = msg_ids[-1] if msg_ids else None
        last_asst_id = None
        for m in reversed(ordered_msgs):
            if m.get('role') == 'assistant':
                last_asst_id = m.get('id')
                break

        current_response_ids = [last_asst_id] if last_asst_id else ([current_id] if current_id else [])

        return {
            "id": conv_id,
            "user_id": self.user_id,
            "title": title,
            "chat": {
                "history": {
                    "messages": qwen_messages,
                    "currentId": current_id,
                    "currentResponseIds": current_response_ids,
                    "pagination": None
                },
                "models": [self.default_model],
                "messages": ordered_msgs
            },
            "updated_at": updated_at,
            "created_at": created_at,
            "share_id": None,
            "archived": False,
            "pinned": False,
            "meta": {
                "timestamp": created_at_ms
            },
            "folder_id": None,
            "currentResponseIds": current_response_ids,
            "currentId": current_id,
            "chat_type": "t2t",
            "models": None,
            "project_id": None
        }

    def _convert_tree(self, conv: Dict[str, Any]) -> Dict[str, Any]:
        """树形分支转换：按 parent_message_uuid 构造多叉树（编辑/重试处显示 < 1/N > 版本切换器）"""
        conv_id = conv.get('uuid') or str(uuid.uuid4())
        title = conv.get('name') or "未命名对话"
        created_at = parse_iso_timestamp(conv.get('created_at'))
        updated_at = parse_iso_timestamp(conv.get('updated_at'))
        created_at_ms = parse_iso_timestamp_ms(conv.get('created_at'))

        raw_messages = conv.get('chat_messages', [])
        if not raw_messages:
            raw_messages = []

        known_ids = {m.get('uuid') for m in raw_messages if m.get('uuid')}

        resolved_parents: Dict[str, Optional[str]] = {}
        children_map: Dict[Optional[str], List[str]] = {None: []}
        ordered_ids: List[str] = []
        prev_msg_id: Optional[str] = None

        for m in raw_messages:
            mid = m.get('uuid') or str(uuid.uuid4())
            ordered_ids.append(mid)
            p = m.get('parent_message_uuid')

            if not p or p == '00000000-0000-4000-8000-000000000000':
                resolved_p = None
            elif p not in known_ids:
                resolved_p = prev_msg_id
            else:
                resolved_p = p

            resolved_parents[mid] = resolved_p
            if resolved_p not in children_map:
                children_map[resolved_p] = []
            children_map[resolved_p].append(mid)

            if mid not in children_map:
                children_map[mid] = []
            prev_msg_id = mid

        qwen_messages: Dict[str, Dict[str, Any]] = {}
        for m in raw_messages:
            mid = m.get('uuid')
            parent_id = resolved_parents.get(mid)
            children_ids = children_map.get(mid, [])
            qwen_msg = self._convert_message_payload(m, mid, parent_id, children_ids)
            qwen_messages[mid] = qwen_msg

        leaf_id = ordered_ids[-1] if ordered_ids else None
        current_id = leaf_id

        last_asst_id = None
        for mid in reversed(ordered_ids):
            if qwen_messages.get(mid, {}).get('role') == 'assistant':
                last_asst_id = mid
                break

        current_response_ids = [last_asst_id] if last_asst_id else ([current_id] if current_id else [])

        active_messages: List[Dict[str, Any]] = []
        curr = current_id
        path_ids: List[str] = []
        visited = set()
        while curr and curr in qwen_messages and curr not in visited:
            visited.add(curr)
            path_ids.append(curr)
            curr = qwen_messages[curr].get('parentId')
        path_ids.reverse()
        active_messages = [qwen_messages[pid] for pid in path_ids]

        return {
            "id": conv_id,
            "user_id": self.user_id,
            "title": title,
            "chat": {
                "history": {
                    "messages": qwen_messages,
                    "currentId": current_id,
                    "currentResponseIds": current_response_ids,
                    "pagination": None
                },
                "models": [self.default_model],
                "messages": active_messages
            },
            "updated_at": updated_at,
            "created_at": created_at,
            "share_id": None,
            "archived": False,
            "pinned": False,
            "meta": {
                "timestamp": created_at_ms
            },
            "folder_id": None,
            "currentResponseIds": current_response_ids,
            "currentId": current_id,
            "chat_type": "t2t",
            "models": None,
            "project_id": None
        }

    def _convert_split(self, conv: Dict[str, Any]) -> List[Dict[str, Any]]:
        """分支拆分转换：将多叉树的每一个独立分支链路拆分为一个单独的完整对话"""
        raw_messages = conv.get('chat_messages', [])
        if not raw_messages:
            return [self._convert_tree(conv)]

        tree_conv = self._convert_tree(conv)
        all_msgs = tree_conv['chat']['history']['messages']

        leaf_ids = [mid for mid, m in all_msgs.items() if len(m.get('childrenIds', [])) == 0]
        if len(leaf_ids) <= 1:
            return [self._convert_tree(conv)]

        base_title = conv.get('name') or "未命名对话"
        created_at = parse_iso_timestamp(conv.get('created_at'))
        updated_at = parse_iso_timestamp(conv.get('updated_at'))
        created_at_ms = parse_iso_timestamp_ms(conv.get('created_at'))

        split_results = []
        for branch_idx, leaf_id in enumerate(leaf_ids, 1):
            curr = leaf_id
            branch_path_ids = []
            visited = set()
            while curr and curr in all_msgs and curr not in visited:
                visited.add(curr)
                branch_path_ids.append(curr)
                curr = all_msgs[curr].get('parentId')
            branch_path_ids.reverse()

            branch_msgs_dict = {}
            branch_msgs_list = []
            for i, mid in enumerate(branch_path_ids):
                orig_msg = all_msgs[mid]
                new_msg = dict(orig_msg)
                new_msg['parentId'] = branch_path_ids[i - 1] if i > 0 else None
                new_msg['childrenIds'] = [branch_path_ids[i + 1]] if i + 1 < len(branch_path_ids) else []
                branch_msgs_dict[mid] = new_msg
                branch_msgs_list.append(new_msg)

            last_asst_id = None
            for m in reversed(branch_msgs_list):
                if m.get('role') == 'assistant':
                    last_asst_id = m.get('id')
                    break

            branch_title = f"{base_title} (分支 {branch_idx}/{len(leaf_ids)})"
            branch_conv_id = f"{conv.get('uuid')}-{branch_idx}"

            split_conv = {
                "id": branch_conv_id,
                "user_id": self.user_id,
                "title": branch_title,
                "chat": {
                    "history": {
                        "messages": branch_msgs_dict,
                        "currentId": leaf_id,
                        "currentResponseIds": [last_asst_id] if last_asst_id else [leaf_id],
                        "pagination": None
                    },
                    "models": [self.default_model],
                    "messages": branch_msgs_list
                },
                "updated_at": updated_at,
                "created_at": created_at,
                "share_id": None,
                "archived": False,
                "pinned": False,
                "meta": {
                    "timestamp": created_at_ms
                },
                "folder_id": None,
                "currentResponseIds": [last_asst_id] if last_asst_id else [leaf_id],
                "currentId": leaf_id,
                "chat_type": "t2t",
                "models": None,
                "project_id": None
            }
            split_results.append(split_conv)

        return split_results

    def convert_single_conversation(self, conv: Dict[str, Any]) -> List[Dict[str, Any]]:
        """根据当前模式转换单组 Claude 对话"""
        if self.mode == 'linear':
            return [self._convert_linear(conv)]
        elif self.mode == 'split':
            return self._convert_split(conv)
        else:  # 'tree' (默认推荐)
            return [self._convert_tree(conv)]

    def convert_all(self, claude_convs: List[Dict[str, Any]]) -> Dict[str, Any]:
        """批量转换所有对话并封装为 Qwen Studio 导出格式"""
        qwen_conv_list = []
        for conv in claude_convs:
            qwen_conv_list.extend(self.convert_single_conversation(conv))

        return {
            "success": True,
            "request_id": str(uuid.uuid4()),
            "data": qwen_conv_list
        }


def auto_detect_files() -> Tuple[Optional[str], Optional[str]]:
    """在当前目录自动探测 Claude 导出文件和 Qwen 导出文件"""
    claude_candidates = []
    for z in glob.glob("*.zip"):
        try:
            with zipfile.ZipFile(z, 'r') as zf:
                if any('conversations' in name for name in zf.namelist()):
                    claude_candidates.append(z)
        except Exception:
            pass

    if os.path.exists("conversations.json"):
        claude_candidates.append("conversations.json")

    qwen_candidates = []
    for j in glob.glob("chat-export-*.json") + glob.glob("qwen-*.json"):
        qwen_candidates.append(j)

    claude_file = claude_candidates[0] if claude_candidates else None
    qwen_file = qwen_candidates[0] if qwen_candidates else None
    return claude_file, qwen_file


def merge_into_qwen_export(existing_qwen_path: str, new_qwen_convs: List[Dict[str, Any]], output_path: str) -> int:
    """将新转换的对话合并到现有的 Qwen Studio 导出文件中"""
    with open(existing_qwen_path, 'r', encoding='utf-8') as f:
        existing_data = json.load(f)

    existing_items: List[Dict[str, Any]] = []
    if isinstance(existing_data, dict):
        existing_items = existing_data.get('data', [])
    elif isinstance(existing_data, list):
        existing_items = existing_data

    existing_ids = {item.get('id') for item in existing_items if isinstance(item, dict)}

    merged_items = []
    added_count = 0
    for conv in new_qwen_convs:
        if conv.get('id') not in existing_ids:
            merged_items.append(conv)
            existing_ids.add(conv.get('id'))
            added_count += 1

    merged_items.extend(existing_items)

    final_payload = {
        "success": True,
        "request_id": str(uuid.uuid4()),
        "data": merged_items
    }

    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(final_payload, f, ensure_ascii=False, indent=2)

    return added_count


def main():
    parser = argparse.ArgumentParser(
        description="Claude2Qwen: 将 Claude 聊天记录导出数据转换为 Qwen Studio 导入格式",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
模式说明 (--mode):
  tree (树形结构, 默认推荐):
      保持 Claude 原始的 parent_message_uuid 多叉树结构。
      在 Qwen 网页端，编辑/重试的消息会以「< 1/N >」版本切换器呈现。
      后续在 Qwen 中继续提问时只发送当前激活分支上下文，最节省 Token。

  linear (平铺展开):
      将所有修改和重试提问平铺为连续对话（Turn 1 -> Turn 2 -> ...）。
      所有问答内容直接在界面展开，不会被折叠进版本切换器中。

  split (分支拆分):
      将多叉树中所有不同的分支路径自动拆分成独立完整的对话（如「标题 (分支 1)」）。

示例:
  1. 默认树形分支模式（节省 Token）:
     python claude2qwen.py

  2. 平铺展开所有内容:
     python claude2qwen.py --mode linear

  3. 分支拆分独立对话模式:
     python claude2qwen.py --mode split

  4. 合并到现有 Qwen 导出文件:
     python claude2qwen.py --merge chat-export-1788056894538.json -o chat-export-merged.json
        """
    )
    parser.add_argument("-i", "--input", help="Claude 导出的 ZIP 压缩包或 conversations.json 文件路径 (不填则自动检测)")
    parser.add_argument("-o", "--output", help="输出的 Qwen Studio 格式 JSON 文件路径 (默认自动生成)")
    parser.add_argument(
        "--mode",
        choices=["tree", "linear", "split"],
        default="tree",
        help="转换模式: tree(树形版本切换器, 默认推荐) / linear(平铺展开) / split(拆分为独立分支对话)"
    )
    parser.add_argument("--merge", help="现有的 Qwen Studio 导出 JSON 文件路径，将 Claude 记录合并到该文件中")
    parser.add_argument("--user-id", "-u", help="Qwen Studio 用户 ID (默认自动从现有的 Qwen 导出文件中提取)")
    parser.add_argument("--model", "-m", default="qwen3.8-max", help="模型标识符 (默认: qwen3.8-max)")
    parser.add_argument("--model-name", default="Qwen3.8-Max", help="模型显示名称 (默认: Qwen3.8-Max)")

    args = parser.parse_args()

    detected_claude, detected_qwen = auto_detect_files()
    input_file = args.input or detected_claude
    if not input_file:
        print("[错误] 未找到 Claude 导出文件！请通过 -i 指定 conversations-000.zip 或 conversations.json 路径。")
        sys.exit(1)

    print(f"[*] 读取 Claude 导出文件: {input_file}")
    print(f"[*] 转换模式: {args.mode.upper()} ({'树形结构(<1/N>版本切换器, 节省Token)' if args.mode == 'tree' else ('平铺连续展示(所有问答不折叠)' if args.mode == 'linear' else '分支拆分为独立对话')})")

    user_id = args.user_id
    qwen_sample_file = args.merge or detected_qwen
    if not user_id and qwen_sample_file and os.path.exists(qwen_sample_file):
        extracted_uid = extract_user_id_from_qwen_file(qwen_sample_file)
        if extracted_uid:
            user_id = extracted_uid
            print(f"[*] 从现有 Qwen 文件 {qwen_sample_file} 自动提取 User ID: {user_id}")

    if not user_id:
        user_id = str(uuid.uuid4())
        print(f"[*] 未指定/提取到 User ID，已生成新 UUID: {user_id}")

    converter = Claude2QwenConverter(
        user_id=user_id,
        default_model=args.model,
        default_model_name=args.model_name,
        mode=args.mode
    )

    try:
        claude_convs = converter.load_claude_conversations(input_file)
        print(f"[*] 成功解析 Claude 原始记录: 共 {len(claude_convs)} 组原始对话")
    except Exception as e:
        print(f"[错误] 解析 Claude 导出文件失败: {e}")
        sys.exit(1)

    conversion_result = converter.convert_all(claude_convs)
    qwen_conv_list = conversion_result['data']

    total_messages = 0
    total_thinking = 0
    total_searches = 0
    total_files = 0
    for conv in qwen_conv_list:
        history_msgs = conv['chat']['history']['messages']
        total_messages += len(history_msgs)
        for mid, msg in history_msgs.items():
            if msg.get('role') == 'user' and msg.get('files'):
                total_files += len(msg['files'])
            if msg.get('role') == 'assistant':
                cl = msg.get('content_list') or []
                for c in cl:
                    if c.get('phase') == 'think':
                        total_thinking += 1
                    elif c.get('phase') == 'web_search':
                        total_searches += 1

    print("\n" + "=" * 55)
    print(f"  [转换完成统计 - {args.mode.upper()} 模式]")
    print(f"  - 生成对话数:      {len(qwen_conv_list):>6} 组")
    print(f"  - 转换消息总数:    {total_messages:>6} 条")
    print(f"  - 深度思考(Think): {total_thinking:>6} 轮")
    print(f"  - 联网搜索(Search):{total_searches:>6} 次")
    print(f"  - 图片/文件附件:   {total_files:>6} 个")
    print("=" * 55 + "\n")

    now_str = int(datetime.datetime.now().timestamp() * 1000)
    if args.merge:
        merge_file = args.merge
        output_file = args.output or f"chat-export-merged-{now_str}.json"
        print(f"[*] 正在合并到现存 Qwen 导出文件: {merge_file}")
        added = merge_into_qwen_export(merge_file, qwen_conv_list, output_file)
        print(f"[+] 合并成功! 新增 {added} 组对话，已输出至: {output_file}")
    else:
        output_file = args.output or f"chat-export-claude.json"
        with open(output_file, 'w', encoding='utf-8') as f:
            json.dump(conversion_result, f, ensure_ascii=False, indent=2)
        print(f"[+] 导出成功! 已生成 Qwen Studio 导入文件: {output_file}")

    print("\n[使用提示]")
    print(f"打开 Qwen Studio (通义千问网页版/客户端)，点击设置中的「导入聊天记录」，选择文件:")
    print(f"--> {os.path.abspath(output_file)}")
    print("即可直接查看导入后的完整对话与思考过程！\n")


if __name__ == "__main__":
    main()
