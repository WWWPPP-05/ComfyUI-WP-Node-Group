"""
Comfyui_WP_Node Group - 自定义节点包
使用V1 API（传统方式）注册节点，兼容性更好
"""
from .nodes.加载图像节点 import ImageLoadNode
from .nodes.提示词预设节点 import PromptPresetNode
from .nodes.分辨率选择器节点 import ResolutionSelectorNode
from .nodes.自动分割图像节点 import ImageSplitNode
from .nodes.API调用工具节点 import WhaleAPINode
from .nodes.导入资产库节点 import WPSaveToLibraryNode
from .nodes.推理模型加载器节点 import WpLlamaLoader
from .nodes.推理节点 import WpLlamaInference
from .nodes.提示词列表节点 import PromptListNode
from .nodes.滑条工具节点 import GoohaiUniversalSlider
from .nodes.文本框节点 import WPTextBoxNode
from .nodes.忽略多组节点 import IgnoreGroupsGuHai
from .nodes.注释节点 import WPAnnotateNode
from .nodes.宫格预设节点 import GonggePresetNode
from .nodes.LoRA堆加载器节点 import LoRAStackLoader
from .nodes.提示词对话节点 import WpPromptAgent
from .nodes.提示词优化节点 import WpPromptOptimizer
from .nodes.图像对比节点 import WPImageComparer
from .nodes.全景图预览节点 import WPPanoramaView
from .nodes.合并文本节点 import WPTextMergeNode
from .nodes.加载图像文件夹节点 import ImageFolderLoadNode
from .nodes.图片选择器节点 import ImageSelector
from .nodes.简易画板节点 import WPSimpleCanvas
from .nodes.三图组合节点 import WPThreeImageCombo
from .nodes.H3段间衔接节点 import H3SegmentBridge
from .nodes.H3视频拼接节点 import H3VideoConcat
from .nodes.H3分段编排节点 import H3SegmentDirector
from .nodes.H3SelfLift采样节点 import H3SelfLiftSampler

# 导入资产库模块（注册API路由）
from .nodes import 资产库节点

NODE_CLASS_MAPPINGS = {
    "WP_ImageLoad": ImageLoadNode,
    "WP_PromptPreset": PromptPresetNode,
    "WP_ResolutionSelector": ResolutionSelectorNode,
    "WP_ImageSplit": ImageSplitNode,
    "WP_WhaleAPI": WhaleAPINode,
    "WP_SaveToLibrary": WPSaveToLibraryNode,
    "WP_LlamaLoader": WpLlamaLoader,
    "WP_LlamaInference": WpLlamaInference,
    "WP_PromptList": PromptListNode,
    "WP_UniversalSlider": GoohaiUniversalSlider,
    "WP_TextBox": WPTextBoxNode,
    "WP_IgnoreGroups": IgnoreGroupsGuHai,
    "WP_Annotate": WPAnnotateNode,
    "WP_GonggePreset": GonggePresetNode,
    "WP_LoRAStackLoader": LoRAStackLoader,
    "WP_PromptAgent": WpPromptAgent,
    "WP_PromptOptimizer": WpPromptOptimizer,
    "WP_ImageComparer": WPImageComparer,
    "WP_PanoramaView": WPPanoramaView,
    "WP_TextMerge": WPTextMergeNode,
    "WP_ImageFolderLoad": ImageFolderLoadNode,
    "WP_ImageSelector": ImageSelector,
    "WP_SimpleCanvas": WPSimpleCanvas,
    "WP_ThreeImageCombo": WPThreeImageCombo,
    "WP_H3SegmentBridge": H3SegmentBridge,
    "WP_H3VideoConcat": H3VideoConcat,
    "WP_H3SegmentDirector": H3SegmentDirector,
    "WP_H3SelfLift": H3SelfLiftSampler,
}

whale_emoji = chr(0x1F433)

NODE_DISPLAY_NAME_MAPPINGS = {
    "WP_ImageLoad": f"{whale_emoji} WP 加载图像",
    "WP_PromptPreset": f"{whale_emoji} WP 提示词预设",
    "WP_ResolutionSelector": f"{whale_emoji} WP 分辨率选择器",
    "WP_ImageSplit": f"{whale_emoji} WP 自动分割图像",
    "WP_WhaleAPI": f"{whale_emoji} WP_API 调用工具",
    "WP_SaveToLibrary": f"{whale_emoji} WP 导入资产库",
    "WP_LlamaLoader": f"{whale_emoji} WP 模型加载器",
    "WP_LlamaInference": f"{whale_emoji} WP 推理节点",
    "WP_PromptList": f"{whale_emoji} WP 提示词列表",
    "WP_UniversalSlider": f"{whale_emoji} WP 滑条工具",
    "WP_TextBox": f"{whale_emoji} WP 文本框",
    "WP_IgnoreGroups": f"{whale_emoji} WP 忽略多组",
    "WP_Annotate": f"{whale_emoji} WP 注释节点",
    "WP_GonggePreset": f"{whale_emoji} WP 宫格预设",
    "WP_LoRAStackLoader": f"{whale_emoji} WP Lora堆加载器（仅模型）",
    "WP_PromptAgent": f"{whale_emoji} WP 提示词对话",
    "WP_PromptOptimizer": f"{whale_emoji} WP 提示词优化",
    "WP_ImageComparer": f"{whale_emoji} WP 图像对比",
    "WP_PanoramaView": f"{whale_emoji} WP 全景图预览",
    "WP_TextMerge": f"{whale_emoji} WP 合并文本",
    "WP_ImageFolderLoad": f"{whale_emoji} WP 加载图像（文件夹）",
    "WP_ImageSelector": f"{whale_emoji} WP 图片选择器",
    "WP_SimpleCanvas": f"{whale_emoji} WP 简易画板",
    "WP_ThreeImageCombo": f"{whale_emoji} WP 三图组合",
    "WP_H3SegmentBridge": f"{whale_emoji} WP H3段间衔接",
    "WP_H3VideoConcat": f"{whale_emoji} WP H3视频拼接",
    "WP_H3SegmentDirector": f"{whale_emoji} WP H3分段编排",
    "WP_H3SelfLift": f"{whale_emoji} WP H3 SelfLift双采",
}

WEB_DIRECTORY = "./js"

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
