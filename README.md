# 农作物病害巡查与管护助手

上传叶片照片，记录作物与可选的田间观测，查看候选病害、证据缺口及复查动作。每位试用者有自己的 GitHub Codespace、病例库和模型用量。

**[打开 GitHub Codespaces 试用](https://codespaces.new/submitting151/crop-care-agent)**

## 第一次试用

1. 用自己的 GitHub 账号登录。在[个人 Codespaces secrets](https://github.com/settings/codespaces) 添加 `DEEPSEEK_API_KEY`，值为自己的 DeepSeek API Key，“Repository access”选择本仓库。也可以在创建环境时按提示填写。请勿把 Key 放进仓库文件、Issue 或截图。
2. 点击上方试用入口，选择 `main` 并创建 Codespace。首次启动会安装 Python 和 Node 依赖并构建前端。就绪后在 **Ports / 端口** 找到 **8080 · 田间巡查工作台**，点击浏览器图标。端口保持 **Private**。
3. 填写作物名，上传有权使用的叶片照片，点击“开始诊断”。照片、相关描述及所选上下文会发送至 DeepSeek，并计入自己的模型用量。河南省冬小麦越冬期有地域资料示例，填写真实的地块与生育期即可。若系统请求补证，在同一病例回传。
4. 测完从 [Codespaces 管理页](https://github.com/codespaces) 停止环境。Codespaces 有独立的计算与存储配额；删除环境会同时删除该环境内未导出的病例。

**已经创建后才加 Key**：停止并重新启动 Codespace 以加载更新的 secret。需要查看启动错误时，在终端运行 `tail -n 40 /tmp/crop-care-preview.log`。如果依赖构建失败，查看 Codespaces 的创建日志，修复后执行 Rebuild Container。

## 项目范围

React 工作台与 FastAPI 共用一个入口；SQLite 把照片、证据版本和运行记录保存在个人环境的 `data/web` 下。病害判断与管护使用不同资料：初筛从病害鉴别资料中找证据，管护根据地区、作物、生育期选择可用复查动作。资料出处保存在 `crop_agent/knowledge`。知识库按作物和地区逐步覆盖；病种候选供巡查复核。雷达图目前仅可在页面预览。

## 开发与本地验证

需要 Python 3.12 和 Node.js 22.12 或更高的兼容版本，设置环境变量 `DEEPSEEK_API_KEY` 后，在项目根目录运行：

```bash
python -m pip install -r requirements-web.txt
npm ci --prefix frontend
npm run build --prefix frontend
python -m uvicorn preview:app --host 127.0.0.1 --port 8080
```

打开 `http://127.0.0.1:8080/`。API 文档在 `/api/docs`。用 `python -m unittest discover -s tests` 和 `python -m unittest discover -s web_tests` 运行随试用版提供的回归检查。

参考图与知识资料来源见 [小麦鉴别资料](crop_agent/knowledge/wheat_facts.json)、[作物病害资料](crop_agent/knowledge/disease_cards.json) 和 [地域资料](crop_agent/knowledge/regional_care.json)。
