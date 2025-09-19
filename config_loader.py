import configparser
import os
from typing import List, Dict, Any


class ConfigLoader:
    """配置文件加载器"""
    
    def __init__(self, config_path: str = 'config.ini'):
        self.config_path = config_path
        self.config = configparser.ConfigParser()
        self._load_config()
    
    def _load_config(self):
        """加载配置文件"""
        if not os.path.exists(self.config_path):
            raise FileNotFoundError(f"配置文件不存在: {self.config_path}")
        
        try:
            self.config.read(self.config_path, encoding='utf-8')
            print(f"✅ 已加载配置文件: {self.config_path}")
        except Exception as e:
            raise Exception(f"加载配置文件失败: {e}")
    
    def get_admin_users(self) -> List[str]:
        """获取管理员用户列表"""
        users_str = self.config.get('Admin', 'admin_users', fallback='yzjiang')
        # 支持逗号分隔的多个管理员
        return [user.strip() for user in users_str.split(',') if user.strip()]
    
    def get_task_command_prefix(self) -> str:
        """获取任务命令前缀"""
        return self.config.get('Admin', 'task_command_prefix', fallback='!task')
    
    def get_service_command_prefix(self) -> str:
        """获取服务用户命令前缀"""
        return self.config.get('Admin', 'service_command_prefix', fallback='!set')
    
    def get_service_users(self) -> List[str]:
        """获取服务用户列表（只能管理向自己发送的定时任务）"""
        users_str = self.config.get('Admin', 'service_users', fallback='')
        return [user.strip() for user in users_str.split(',') if user.strip()]
    
    def get_service_groups(self) -> List[str]:
        """获取服务群聊列表（群内@我时触发特定指令）"""
        groups_str = self.config.get('Admin', 'service_groups', fallback='')
        return [grp.strip() for grp in groups_str.split(',') if grp.strip()]
    
    def get_db_path(self) -> str:
        """获取数据库路径"""
        return self.config.get('Database', 'db_path', fallback='wx_auto.db')
    
    def get_log_retention_days(self) -> int:
        """获取日志保留天数"""
        return self.config.getint('Logging', 'log_retention_days', fallback=30)
    
    def get_debug_mode(self) -> bool:
        """获取调试模式"""
        return self.config.getboolean('Logging', 'debug_mode', fallback=True)
    
    def get_default_exact_match(self) -> bool:
        """获取默认精确匹配设置"""
        return self.config.getboolean('Tasks', 'default_exact_match', fallback=True)
    
    def get_default_random_range(self) -> int:
        """获取默认随机时间范围"""
        return self.config.getint('Tasks', 'default_random_range', fallback=30)

    def get_default_expire_days_admin(self) -> int:
        """获取管理员默认到期天数（0或缺省=永久）"""
        return self.config.getint('Tasks', 'default_expire_days_admin', fallback=0)

    def get_default_expire_days_service(self) -> int:
        """获取服务用户默认到期天数（>0 按天，0或缺省=永久）"""
        return self.config.getint('Tasks', 'default_expire_days_service', fallback=30)
    
    def get_default_match_type(self) -> str:
        """获取默认匹配类型"""
        return self.config.get('Listeners', 'default_match_type', fallback='exact')
    
    def get_default_case_sensitive(self) -> bool:
        """获取默认大小写敏感设置"""
        return self.config.getboolean('Listeners', 'default_case_sensitive', fallback=False)
    
    def reload(self):
        """重新加载配置文件"""
        self._load_config()
        print("🔄 配置文件已重新加载")
    
    def get_all_config(self) -> Dict[str, Any]:
        """获取所有配置项（用于调试）"""
        config_dict = {}
        for section in self.config.sections():
            config_dict[section] = dict(self.config[section])
        return config_dict
    
    def print_config(self):
        """打印当前配置"""
        print("📋 当前配置信息:")
        print(f"  管理员用户: {self.get_admin_users()}")
        print(f"  服务用户: {self.get_service_users()}")
        print(f"  服务群聊: {self.get_service_groups()}")
        print(f"  管理员命令前缀: {self.get_task_command_prefix()}")
        print(f"  服务用户命令前缀: {self.get_service_command_prefix()}")
        print(f"  数据库路径: {self.get_db_path()}")
        print(f"  日志保留天数: {self.get_log_retention_days()}")
        print(f"  调试模式: {self.get_debug_mode()}")
        print(f"  默认精确匹配: {self.get_default_exact_match()}")
        print(f"  默认随机范围: {self.get_default_random_range()}分钟")
        print(f"  管理员默认到期天数: {self.get_default_expire_days_admin()} (0=永久)")
        print(f"  服务用户默认到期天数: {self.get_default_expire_days_service()} (0=永久)")
        print(f"  默认匹配类型: {self.get_default_match_type()}")
        print(f"  默认区分大小写: {self.get_default_case_sensitive()}")
        print(f"  Web服务: http://{self.get_web_host()}:{self.get_web_port()} (debug={self.get_web_debug()})")
        print(f"  Web管理员: {self.get_web_admin_username()}")

    # ============== Web 配置 ==============
    def get_web_host(self) -> str:
        return self.config.get('Web', 'host', fallback='127.0.0.1')

    def get_web_port(self) -> int:
        return self.config.getint('Web', 'port', fallback=5000)

    def get_web_debug(self) -> bool:
        return self.config.getboolean('Web', 'debug', fallback=False)

    def get_web_secret_key(self) -> str:
        # 注意：生产环境请务必修改
        return self.config.get('Web', 'secret_key', fallback='change-this-secret-in-config-please')

    def get_web_admin_username(self) -> str:
        return self.config.get('Web', 'admin_username', fallback='admin')

    def get_web_admin_password(self) -> str:
        # 简化实现：明文口令；也可扩展为哈希
        return self.config.get('Web', 'admin_password', fallback='admin123')

    def get_service_access_token(self) -> str:
        # 服务用户提交任务的简易访问令牌，可选
        return self.config.get('Web', 'service_access_token', fallback='')

    # ============== 服务码配置 ==============
    def get_permanent_service_codes(self) -> List[str]:
        """从配置读取永久服务码列表，逗号分隔。可为空。"""
        try:
            codes = self.config.get('Web', 'permanent_service_codes', fallback='')
        except Exception:
            codes = ''
        return [c.strip() for c in codes.split(',') if c.strip()]

    def get_privileged_service_codes(self) -> List[str]:
        """从配置读取特权邀请服务码列表（一次性、无保质期）。逗号分隔。"""
        try:
            codes = self.config.get('Web', 'privileged_invite_codes', fallback='')
        except Exception:
            codes = ''
        return [c.strip() for c in codes.split(',') if c.strip()]


# 全局配置实例
config = ConfigLoader()


if __name__ == '__main__':
    # 测试配置加载
    try:
        config.print_config()
    except Exception as e:
        print(f"❌ 配置加载失败: {e}")