"""
配置加载

从环境变量读取 Neo4j 默认连接信息。可通过 configure_neo4j 工具动态覆盖。
"""

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Neo4jTarget:
    """Neo4j 连接目标"""
    uri: str
    user: str
    password: str

    def as_dict(self) -> dict:
        return {"uri": self.uri, "user": self.user, "password": self.password}


def get_env_neo4j_target() -> Neo4jTarget | None:
    """从环境变量获取 Neo4j 配置；URI 和密码齐备才返回，否则 None"""
    uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    user = os.environ.get("NEO4J_USER", "neo4j")
    password = os.environ.get("NEO4J_PASSWORD", "")
    if not password:
        return None
    return Neo4jTarget(uri=uri, user=user, password=password)


def get_data_dir() -> Path:
    """Job 进度数据目录（包目录下的 .data/jobs）"""
    data_dir = Path(__file__).parent.parent / ".data" / "jobs"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir
