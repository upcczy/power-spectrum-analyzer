![平均功率谱分析器](assets/readme-banner.png)

# 平均功率谱分析器

本地离线分析平均功率谱，完成反射峰测量并保存标注图与测量记录。

- 导入 MRC/MRCS 谱图，关联 CS 倒空间标定。
- 测量峰位置、空间频率、特征间距和峰间夹角。
- 导出 PNG/SVG 标注图、CSV 数值，保存与载入 JSON 项目。

## 开始使用

从 [Releases](https://github.com/upcczy/power-spectrum-analyzer/releases) 下载 Windows x64 程序 ZIP，完整解压后双击 `PowerSpectrumAnalyzer.exe`；请保留整个程序文件夹。

导入谱图与 CS → 确认标定和零频中心 → 点选反射峰或运行弧峰分析 → 导出图表与记录。

反射峰夹角不直接等同于螺旋 twist。详细方法见 [实现说明](IMPLEMENTATION_NOTES.md)。

源码运行使用 Python 3.12，在项目目录执行：

```powershell
python -m pip install -r requirements.txt
python app.py
```
