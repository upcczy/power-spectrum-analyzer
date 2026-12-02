# 实现依据与复现记录

本软件面向 Windows x64，本地打开用户提供的功率谱及配套元数据，不访问 CryoSPARC 服务。主要数值流程为本项目实现。

## 参考项目

- [PyQtGraph ImageItem 示例](https://github.com/pyqtgraph/pyqtgraph/blob/master/pyqtgraph/examples/ImageItem.py)：采用 ImageItem + ViewBox，固定长宽比，确保每个原始像素等比例显示；将图像坐标和可视缩放分开。
- [PyQtGraph MIT 许可证](https://github.com/pyqtgraph/pyqtgraph/blob/master/LICENSE.txt)：使用该库的交互绘图和峰标记组件。
- [PyHI](https://github.com/xuewuzhang-UTSW/PyHI)：参考其功率谱/层线的交互测量思路与堆栈处理需求。没有复制其源代码，本软件没有实现其螺旋层线索引、Bessel 阶数分配或三维螺旋参数求解。
- [Qt for Python 部署说明](https://doc.qt.io/qtforpython-6/deployment/index.html)：使用本地 Qt Widgets 桌面界面，将 Python 和运行依赖打包在发布文件夹中。

## 数值验证

仓库测试使用已知角度、旋转轴和非整数中心的合成弧峰，检查三种测法的角度恢复、峰半径、输入只读、无效区域拒绝和零频处理。I/O、导出及 Qt 工作流测试使用临时生成的 MRC/CS 和项目文件，不依赖私人实验数据。

软件读取所选 CS 中实际的倒空间采样间隔；没有有效 CS 时保持未标定，或由用户手动输入。MRC 头部的实空间像素大小不作为倒空间标定。初始环带和角窗口是可编辑的界面默认值，使用时必须根据当前谱图调整。

图像显示对比度独立于测量数据。局部拟合、角向重心和最高像素是三种独立估计方式。角分离取所选峰相对零频中心的两条向量之间的小夹角。峰的径向 d=1/|f| 与轴向分量倒数分列保存。

保存项目 JSON 不包含原始强度图像，重新载入时需要原始文件。恢复已标记峰和设置后，点击“运行分析”重新生成剖面。

## Windows 打包修正

本机构建曾由宿主 PATH 误采集 Poppler 的 `icuuc.dll`（ICU 78，入口含 `_78` 后缀）。Qt6Core 需要 Windows ICU 的 20 个无版本后缀入口；错误包因此在导入 QtCore 时出现 `ERROR_PROC_NOT_FOUND`。构建脚本现在为构建子进程设置独立 PATH/PYTHONPATH，`windows.spec` 明确排除这类 ICU DLL，运行时使用 Windows System32 的 ICU。不会更改系统环境变量或复制替换系统 DLL。

发布版可用隐藏的开发校验参数 `--mrc FILE --cs FILE --self-check OUTPUT_DIR` 在不显示窗口的情况下，通过同一个 MainWindow 流程读取、拟合并导出 PNG/SVG/CSV/JSON，最后写入 `check_report.json`。报告记录 `frozen`，用以区分源码检查和真实 EXE 检查。
