"""
任务导出工具模块
支持多种格式和视图类型的任务导出功能
"""

import io
import csv
import json
import logging
import os
from datetime import datetime, date, timedelta
from typing import Dict, List, Any, Optional, Union
from dataclasses import dataclass, asdict
from abc import ABC, abstractmethod
from enum import Enum

try:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    OPENPYXL_AVAILABLE = True
except ImportError:
    OPENPYXL_AVAILABLE = False
    logging.warning("openpyxl 未安装，Excel导出功能不可用")

try:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    REPORTLAB_AVAILABLE = True
except ImportError:
    REPORTLAB_AVAILABLE = False
    logging.warning("reportlab 未安装，PDF导出功能不可用")


class ExportFormat(Enum):
    """导出格式枚举"""
    EXCEL = "excel"
    CSV = "csv"
    JSON = "json"
    PDF = "pdf"


class ViewType(Enum):
    """视图类型枚举"""
    DAY = "day"
    WEEK = "week"
    MONTH = "month"


@dataclass
class ExportConfig:
    """导出配置"""
    format: ExportFormat
    view_type: ViewType
    year: int
    month: int
    filters: Dict[str, Any]
    include_metadata: bool = True
    max_rows_per_sheet: int = 1000  # Excel分页限制


@dataclass
class TaskData:
    """任务数据结构"""
    id: str
    type: str
    message: str
    target_user: str
    time: str
    enabled: bool
    created_by: str
    created_role: str
    created_at: Optional[str] = None
    expire_at: Optional[str] = None
    last_sent_date: Optional[str] = None
    # 扩展字段
    hour: Optional[int] = None
    minute: Optional[int] = None
    weekday: Optional[int] = None
    random_range_minutes: Optional[int] = None
    exact: Optional[bool] = None
    is_yearly_repeat: Optional[bool] = None
    is_range_task: Optional[bool] = None
    start_hour: Optional[int] = None
    start_minute: Optional[int] = None
    end_hour: Optional[int] = None
    end_minute: Optional[int] = None


class BaseExporter(ABC):
    """导出器基类"""
    
    def __init__(self, config: ExportConfig):
        self.config = config
        self.logger = logging.getLogger(f"{self.__class__.__name__}")
    
    @abstractmethod
    def export(self, tasks: List[TaskData]) -> bytes:
        """导出任务数据"""
        pass
    
    def validate_tasks(self, tasks: List[TaskData]) -> List[TaskData]:
        """验证和清理任务数据"""
        if not tasks:
            return []
        
        valid_tasks = []
        for task in tasks:
            try:
                # 基本验证
                if not task.id or not task.type:
                    continue
                
                # 数据清理
                if isinstance(task.created_at, date):
                    task.created_at = task.created_at.isoformat()
                if isinstance(task.expire_at, date):
                    task.expire_at = task.expire_at.isoformat()
                if isinstance(task.last_sent_date, date):
                    task.last_sent_date = task.last_sent_date.isoformat()
                
                valid_tasks.append(task)
            except Exception as e:
                self.logger.warning(f"跳过无效任务 {getattr(task, 'id', 'unknown')}: {e}")
                continue
        
        return valid_tasks
    
    def get_filename(self, prefix: str = "任务列表") -> str:
        """生成文件名"""
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        view_suffix = {
            ViewType.DAY: "日视图",
            ViewType.WEEK: "周视图", 
            ViewType.MONTH: "月视图"
        }.get(self.config.view_type, "视图")
        
        format_ext = {
            ExportFormat.EXCEL: "xlsx",
            ExportFormat.CSV: "csv",
            ExportFormat.JSON: "json",
            ExportFormat.PDF: "pdf"
        }.get(self.config.format, "txt")
        
        return f"{prefix}_{view_suffix}_{self.config.year}_{self.config.month}_{timestamp}.{format_ext}"


class ExcelExporter(BaseExporter):
    """Excel导出器"""
    
    def export(self, tasks: List[TaskData]) -> bytes:
        if not OPENPYXL_AVAILABLE:
            raise ImportError("openpyxl 未安装，无法导出Excel文件")
        
        tasks = self.validate_tasks(tasks)
        if not tasks:
            raise ValueError("没有有效的任务数据")
        
        wb = Workbook()
        ws = wb.active
        ws.title = f"{self.config.view_type.value.title()}视图任务"
        
        # 设置表头
        headers = self._get_headers()
        self._setup_headers(ws, headers)
        
        # 填充数据
        self._fill_data(ws, tasks, headers)
        
        # 调整列宽和样式
        self._adjust_columns(ws, headers)
        
        # 保存到内存
        output = io.BytesIO()
        wb.save(output)
        output.seek(0)
        return output.getvalue()
    
    def _get_headers(self) -> List[str]:
        """获取表头"""
        base_headers = ["任务ID", "类型", "目标用户", "消息内容", "时间设置", "状态", "创建者", "创建角色"]
        
        if self.config.include_metadata:
            base_headers.extend(["创建时间", "过期时间", "最后发送"])
        
        # 根据视图类型添加特定字段
        if self.config.view_type == ViewType.DAY:
            base_headers.extend(["小时", "分钟", "随机范围", "精确匹配"])
        elif self.config.view_type == ViewType.WEEK:
            base_headers.extend(["星期", "小时", "分钟", "随机范围", "精确匹配"])
        elif self.config.view_type == ViewType.MONTH:
            base_headers.extend(["年度重复"])
        
        return base_headers
    
    def _setup_headers(self, ws, headers: List[str]):
        """设置表头样式"""
        header_font = Font(bold=True, color="FFFFFF", size=12)
        header_fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
        header_alignment = Alignment(horizontal="center", vertical="center")
        
        for col, header in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col, value=header)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = header_alignment
    
    def _fill_data(self, ws, tasks: List[TaskData], headers: List[str]):
        """填充数据"""
        for row, task in enumerate(tasks, 2):
            col = 1
            ws.cell(row=row, column=col, value=task.id); col += 1
            ws.cell(row=row, column=col, value=self._get_task_type_name(task.type)); col += 1
            ws.cell(row=row, column=col, value=task.target_user); col += 1
            ws.cell(row=row, column=col, value=task.message); col += 1
            ws.cell(row=row, column=col, value=task.time); col += 1
            ws.cell(row=row, column=col, value='启用' if task.enabled else '禁用'); col += 1
            ws.cell(row=row, column=col, value=task.created_by); col += 1
            ws.cell(row=row, column=col, value=task.created_role); col += 1
            
            if self.config.include_metadata:
                ws.cell(row=row, column=col, value=task.created_at); col += 1
                ws.cell(row=row, column=col, value=task.expire_at); col += 1
                ws.cell(row=row, column=col, value=task.last_sent_date); col += 1
            
            # 视图特定字段
            if self.config.view_type == ViewType.DAY:
                ws.cell(row=row, column=col, value=task.hour); col += 1
                ws.cell(row=row, column=col, value=task.minute); col += 1
                ws.cell(row=row, column=col, value=task.random_range_minutes); col += 1
                ws.cell(row=row, column=col, value='是' if task.exact else '否'); col += 1
            elif self.config.view_type == ViewType.WEEK:
                ws.cell(row=row, column=col, value=self._get_weekday_name(task.weekday)); col += 1
                ws.cell(row=row, column=col, value=task.hour); col += 1
                ws.cell(row=row, column=col, value=task.minute); col += 1
                ws.cell(row=row, column=col, value=task.random_range_minutes); col += 1
                ws.cell(row=row, column=col, value='是' if task.exact else '否'); col += 1
            elif self.config.view_type == ViewType.MONTH:
                ws.cell(row=row, column=col, value='是' if task.is_yearly_repeat else '否'); col += 1
    
    def _adjust_columns(self, ws, headers: List[str]):
        """调整列宽"""
        for col in range(1, len(headers) + 1):
            column_letter = get_column_letter(col)
            max_length = 0
            
            for row in range(1, ws.max_row + 1):
                cell = ws.cell(row=row, column=col)
                try:
                    if cell.value:
                        max_length = max(max_length, len(str(cell.value)))
                except:
                    pass
            
            adjusted_width = min(max(max_length + 2, 10), 50)
            ws.column_dimensions[column_letter].width = adjusted_width
    
    def _get_task_type_name(self, task_type: str) -> str:
        """获取任务类型中文名称"""
        type_map = {
            'daily': '每日',
            'weekly': '每周', 
            'specific_date': '指定日期'
        }
        return type_map.get(task_type, task_type)
    
    def _get_weekday_name(self, weekday: Optional[int]) -> str:
        """获取星期名称"""
        if weekday is None:
            return ''
        weekdays = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
        return weekdays[weekday] if 0 <= weekday < 7 else str(weekday)


class CSVExporter(BaseExporter):
    """CSV导出器"""
    
    def export(self, tasks: List[TaskData]) -> bytes:
        tasks = self.validate_tasks(tasks)
        if not tasks:
            raise ValueError("没有有效的任务数据")
        
        output = io.StringIO()
        writer = csv.writer(output)
        
        # 写入表头
        headers = self._get_headers()
        writer.writerow(headers)
        
        # 写入数据
        for task in tasks:
            row = self._task_to_row(task, headers)
            writer.writerow(row)
        
        output.seek(0)
        return output.getvalue().encode('utf-8-sig')
    
    def _get_headers(self) -> List[str]:
        """获取表头"""
        base_headers = ["任务ID", "类型", "目标用户", "消息内容", "时间设置", "状态", "创建者", "创建角色"]
        
        if self.config.include_metadata:
            base_headers.extend(["创建时间", "过期时间", "最后发送"])
        
        # 根据视图类型添加特定字段
        if self.config.view_type == ViewType.DAY:
            base_headers.extend(["小时", "分钟", "随机范围", "精确匹配"])
        elif self.config.view_type == ViewType.WEEK:
            base_headers.extend(["星期", "小时", "分钟", "随机范围", "精确匹配"])
        elif self.config.view_type == ViewType.MONTH:
            base_headers.extend(["年度重复"])
        
        return base_headers
    
    def _task_to_row(self, task: TaskData, headers: List[str]) -> List[str]:
        """将任务转换为行数据"""
        row = [
            task.id,
            self._get_task_type_name(task.type),
            task.target_user,
            task.message,
            task.time,
            '启用' if task.enabled else '禁用',
            task.created_by,
            task.created_role
        ]
        
        if self.config.include_metadata:
            row.extend([
                task.created_at or '',
                task.expire_at or '',
                task.last_sent_date or ''
            ])
        
        # 视图特定字段
        if self.config.view_type == ViewType.DAY:
            row.extend([
                str(task.hour) if task.hour is not None else '',
                str(task.minute) if task.minute is not None else '',
                str(task.random_range_minutes) if task.random_range_minutes is not None else '',
                '是' if task.exact else '否'
            ])
        elif self.config.view_type == ViewType.WEEK:
            row.extend([
                self._get_weekday_name(task.weekday),
                str(task.hour) if task.hour is not None else '',
                str(task.minute) if task.minute is not None else '',
                str(task.random_range_minutes) if task.random_range_minutes is not None else '',
                '是' if task.exact else '否'
            ])
        elif self.config.view_type == ViewType.MONTH:
            row.extend([
                '是' if task.is_yearly_repeat else '否'
            ])
        
        return row
    
    def _get_task_type_name(self, task_type: str) -> str:
        """获取任务类型中文名称"""
        type_map = {
            'daily': '每日',
            'weekly': '每周', 
            'specific_date': '指定日期'
        }
        return type_map.get(task_type, task_type)
    
    def _get_weekday_name(self, weekday: Optional[int]) -> str:
        """获取星期名称"""
        if weekday is None:
            return ''
        weekdays = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
        return weekdays[weekday] if 0 <= weekday < 7 else str(weekday)


class JSONExporter(BaseExporter):
    """JSON导出器"""
    
    def export(self, tasks: List[TaskData]) -> bytes:
        tasks = self.validate_tasks(tasks)
        if not tasks:
            raise ValueError("没有有效的任务数据")
        
        # 构建导出数据结构
        export_data = {
            "export_info": {
                "export_time": datetime.now().isoformat(),
                "view_type": self.config.view_type.value,
                "year": self.config.year,
                "month": self.config.month,
                "filters": self.config.filters,
                "total_tasks": len(tasks)
            },
            "tasks": [asdict(task) for task in tasks]
        }
        
        # 转换为JSON字符串
        json_str = json.dumps(
            export_data, 
            ensure_ascii=False, 
            indent=2, 
            default=str
        )
        
        return json_str.encode('utf-8')
    
    def _task_to_dict(self, task: TaskData) -> Dict[str, Any]:
        """将任务转换为字典"""
        return asdict(task)


class PDFExporter(BaseExporter):
    """PDF导出器"""
    
    def __init__(self, config: ExportConfig):
        super().__init__(config)
        self._setup_chinese_fonts()
    
    def _setup_chinese_fonts(self):
        """设置中文字体支持"""
        try:
            # 尝试注册系统中文字体
            import platform
            system = platform.system()
            
            if system == "Windows":
                # Windows系统字体路径
                font_paths = [
                    "C:/Windows/Fonts/simsun.ttc",  # 宋体
                    "C:/Windows/Fonts/msyh.ttc",    # 微软雅黑
                    "C:/Windows/Fonts/simhei.ttf",  # 黑体
                ]
            elif system == "Darwin":  # macOS
                font_paths = [
                    "/System/Library/Fonts/PingFang.ttc",  # 苹方
                    "/System/Library/Fonts/STHeiti Light.ttc",  # 华文黑体
                ]
            else:  # Linux
                font_paths = [
                    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                ]
            
            # 尝试注册字体
            for font_path in font_paths:
                try:
                    if os.path.exists(font_path):
                        pdfmetrics.registerFont(TTFont('ChineseFont', font_path))
                        self.chinese_font = 'ChineseFont'
                        break
                except:
                    continue
            else:
                # 如果系统字体都不可用，使用UnicodeCIDFont
                pdfmetrics.registerFont(UnicodeCIDFont('STSong-Light'))
                self.chinese_font = 'STSong-Light'
                
        except Exception as e:
            self.logger.warning(f"中文字体设置失败: {e}")
            # 降级到默认字体
            self.chinese_font = 'Helvetica'
    
    def export(self, tasks: List[TaskData]) -> bytes:
        if not REPORTLAB_AVAILABLE:
            raise ImportError("reportlab 未安装，无法导出PDF文件")
        
        tasks = self.validate_tasks(tasks)
        if not tasks:
            raise ValueError("没有有效的任务数据")
        
        output = io.BytesIO()
        doc = SimpleDocTemplate(output, pagesize=A4)
        story = []
        
        # 添加标题和元信息
        self._add_header(story)
        
        # 添加任务表格
        self._add_task_table(story, tasks)
        
        # 构建PDF
        doc.build(story)
        output.seek(0)
        return output.getvalue()
    
    def _add_header(self, story):
        """添加页眉"""
        styles = getSampleStyleSheet()
        
        # 标题样式 - 使用中文字体
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Title'],
            fontName=self.chinese_font,
            fontSize=18,
            spaceAfter=20,
            alignment=1  # 居中
        )
        
        # 获取视图类型中文名称
        view_names = {
            ViewType.DAY: "日视图",
            ViewType.WEEK: "周视图",
            ViewType.MONTH: "月视图"
        }
        view_name = view_names.get(self.config.view_type, "视图")
        
        title = Paragraph(f"任务列表 - {view_name}", title_style)
        story.append(title)
        
        # 元信息样式 - 使用中文字体
        info_style = ParagraphStyle(
            'CustomInfo',
            parent=styles['Normal'],
            fontName=self.chinese_font,
            fontSize=10,
            spaceAfter=6
        )
        
        story.append(Paragraph(f"导出时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", info_style))
        story.append(Paragraph(f"视图类型: {view_name}", info_style))
        story.append(Paragraph(f"年月: {self.config.year}-{self.config.month:02d}", info_style))
        story.append(Spacer(1, 20))
    
    def _add_task_table(self, story, tasks: List[TaskData]):
        """添加任务表格"""
        # 获取表头
        headers = self._get_headers()
        
        # 构建表格数据
        table_data = [headers]
        
        # 限制PDF行数以避免过大
        max_rows = min(len(tasks), 100)
        for task in tasks[:max_rows]:
            row = self._task_to_row(task, headers)
            table_data.append(row)
        
        if len(tasks) > max_rows:
            table_data.append([f"... 还有 {len(tasks) - max_rows} 个任务", "", "", "", ""])
        
        # 创建表格
        table = Table(table_data, colWidths=[1.2*inch, 1.5*inch, 1.2*inch, 2.5*inch, 1*inch])
        
        # 设置表格样式
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.grey),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), self.chinese_font),
            ('FONTSIZE', (0, 0), (-1, 0), 10),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
            ('BACKGROUND', (0, 1), (-1, -1), colors.beige),
            ('GRID', (0, 0), (-1, -1), 1, colors.black),
            ('FONTSIZE', (0, 1), (-1, -1), 8),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            # 为数据行设置中文字体
            ('FONTNAME', (0, 1), (-1, -1), self.chinese_font),
        ]))
        
        story.append(table)
    
    def _get_headers(self) -> List[str]:
        """获取表头（PDF版本简化）"""
        return ["任务ID", "类型", "目标用户", "消息内容", "状态"]
    
    def _task_to_row(self, task: TaskData, headers: List[str]) -> List[str]:
        """将任务转换为行数据（PDF版本简化）"""
        # 确保中文字符正确编码
        def safe_str(value):
            if isinstance(value, str):
                # 处理可能的编码问题
                try:
                    return value.encode('utf-8').decode('utf-8')
                except:
                    return str(value)
            return str(value)
        
        return [
            safe_str(task.id)[:15] + "..." if len(str(task.id)) > 15 else safe_str(task.id),
            safe_str(self._get_task_type_name(task.type)),
            safe_str(task.target_user)[:12] + "..." if len(str(task.target_user)) > 12 else safe_str(task.target_user),
            safe_str(task.message)[:25] + "..." if len(str(task.message)) > 25 else safe_str(task.message),
            safe_str('启用' if task.enabled else '禁用')
        ]
    
    def _get_task_type_name(self, task_type: str) -> str:
        """获取任务类型中文名称"""
        type_map = {
            'daily': '每日',
            'weekly': '每周', 
            'specific_date': '指定日期'
        }
        return type_map.get(task_type, task_type)


class ExportManager:
    """导出管理器"""
    
    def __init__(self):
        self.exporters = {
            ExportFormat.EXCEL: ExcelExporter,
            ExportFormat.CSV: CSVExporter,
            ExportFormat.JSON: JSONExporter,
            ExportFormat.PDF: PDFExporter
        }
        self.logger = logging.getLogger("ExportManager")
    
    def export_tasks(self, config: ExportConfig, tasks: List[TaskData]) -> bytes:
        """导出任务数据"""
        try:
            # 获取对应的导出器
            exporter_class = self.exporters.get(config.format)
            if not exporter_class:
                raise ValueError(f"不支持的导出格式: {config.format}")
            
            # 创建导出器实例
            exporter = exporter_class(config)
            
            # 执行导出
            result = exporter.export(tasks)
            
            self.logger.info(f"成功导出 {len(tasks)} 个任务，格式: {config.format.value}")
            return result
            
        except Exception as e:
            self.logger.error(f"导出失败: {e}")
            raise
    
    def get_supported_formats(self) -> List[str]:
        """获取支持的导出格式"""
        formats = []
        
        if OPENPYXL_AVAILABLE:
            formats.append(ExportFormat.EXCEL.value)
        if True:  # CSV always available
            formats.append(ExportFormat.CSV.value)
        if True:  # JSON always available
            formats.append(ExportFormat.JSON.value)
        if REPORTLAB_AVAILABLE:
            formats.append(ExportFormat.PDF.value)
        
        return formats
    
    def validate_config(self, config: ExportConfig) -> bool:
        """验证导出配置"""
        try:
            # 检查格式支持
            if config.format not in self.exporters:
                return False
            
            # 检查视图类型
            if config.view_type not in ViewType:
                return False
            
            # 检查日期范围
            if not (1 <= config.month <= 12):
                return False
            if config.year < 1900 or config.year > 2100:
                return False
            
            return True
            
        except Exception:
            return False


def create_task_data_from_dict(task_dict: Dict[str, Any]) -> TaskData:
    """从字典创建任务数据对象"""
    try:
        return TaskData(
            id=task_dict.get('id', ''),
            type=task_dict.get('type', ''),
            message=task_dict.get('message', ''),
            target_user=task_dict.get('target_user', ''),
            time=task_dict.get('time', ''),
            enabled=task_dict.get('enabled', True),
            created_by=task_dict.get('created_by', ''),
            created_role=task_dict.get('created_role', ''),
            created_at=task_dict.get('created_at'),
            expire_at=task_dict.get('expire_at'),
            last_sent_date=task_dict.get('last_sent_date'),
            hour=task_dict.get('hour'),
            minute=task_dict.get('minute'),
            weekday=task_dict.get('weekday'),
            random_range_minutes=task_dict.get('random_range_minutes'),
            exact=task_dict.get('exact'),
            is_yearly_repeat=task_dict.get('is_yearly_repeat'),
            is_range_task=task_dict.get('is_range_task'),
            start_hour=task_dict.get('start_hour'),
            start_minute=task_dict.get('start_minute'),
            end_hour=task_dict.get('end_hour'),
            end_minute=task_dict.get('end_minute')
        )
    except Exception as e:
        logging.error(f"创建任务数据对象失败: {e}")
        # 返回最小化的任务数据
        return TaskData(
            id=task_dict.get('id', 'unknown'),
            type=task_dict.get('type', 'unknown'),
            message=task_dict.get('message', ''),
            target_user=task_dict.get('target_user', ''),
            time=task_dict.get('time', ''),
            enabled=task_dict.get('enabled', True),
            created_by=task_dict.get('created_by', ''),
            created_role=task_dict.get('created_role', '')
        ) 