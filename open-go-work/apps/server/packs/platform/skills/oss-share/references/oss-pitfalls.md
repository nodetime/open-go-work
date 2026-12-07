# OSS 分享踩坑实录(2026-09-14 实战验证)

症状 → 根因 → 解法,全部经过实测验证。排错时先查这里。

## 1. 点开链接强制下载,不是预览 ⭐ 最大的坑

- **症状**:`xx.html` 对象的链接,浏览器/微信点开直接下载
- **根因**:OSS 默认域名(`*.aliyuncs.com`)对 **key 以 `.html`/`.htm` 结尾**的对象强制加 `Content-Disposition: attachment`(防钓鱼)。判定看**后缀**,不看 Content-Type
- **无效方案**(实测):签名 URL 加 `response-content-disposition=inline` 参数——被策略忽略
- **有效解**:上传时 key **去掉 `.html` 后缀**(浏览器按 Content-Type 渲染,不需要后缀)。脚本已内置自动去后缀;`--name` 显式带 `.html` 会复现
- **备选**:`--pdf` 转 PDF(PDF 后缀不受限,浏览器原生预览)
- **治本**:bucket 绑定自定义域名后不受此限制

## 2. 签名 URL 用 curl -I 测试返回 403

- **症状**:`curl -sI <签名URL>` 403,但浏览器/curl GET 正常
- **根因**:签名按 method 计算,`sign_url("GET", ...)` 只对 GET 有效,HEAD 是另一个 method
- **教训**:验证链接用 `curl -s -D - -o /dev/null`(GET + 打印头),别用 `-I`

## 3. forever 报 "Put public object acl is not allowed"

- **根因**:两层独立拦截,要都放行
  1. bucket 的「阻止公共访问」开关(OSS 控制台 → 数据安全;`response-content-disposition` 无关,这是 EC 0016-00000901)
  2. RAM 策略缺 `oss:PutObjectAcl` / `oss:GetObjectAcl`
- **诊断法**:`get_object_acl` 成功 → RAM 已通,卡在开关;403 → RAM 未生效

## 4. 长时效签名 URL 不是"永久"

- **根因**:签名基于 AK/SK 的 HMAC,**密钥一轮换,所有存量签名 URL 全部失效**
- **正确做法**:永久 = 对象 ACL `public-read`(无签名干净 URL);撤回 = `private`(链接即刻 403)

## 5. 内网 endpoint 的签名 URL 外部打不开

- **症状**:用 `oss-cn-<region>-internal.aliyuncs.com` 生成的链接,外部访问超时
- **根因**:签名 URL 的域名就是 endpoint 域名,内网域名公网不可达
- **解**:上传走内网 endpoint(同地域 ECS 免流量费),生成 URL 时替换为公网 endpoint(脚本 `get_public_bucket` 自动做)

## 6. 其他教训

| 坑 | 说明 |
|---|---|
| md 不加 `--render` 裸传 | 浏览器只显示纯文本源码 |
| 同名对象互相覆盖 | key 是 `share/日期/名字`,同日同名直接覆盖,重传前换 `--name` |
| weasyprint 中文变方块 | 需要系统 CJK 字体(`fonts-noto-cjk`)+ libpango 系统库,纯 pip 不够 |
| 密钥安全 | AK/SK 只存 `scripts/.env`(600);进过聊天记录/命令行就轮换;RAM 子账号最小权限使泄露损失可控 |
| 私有 bucket 的对象 + 签名 URL | 对象转 `private` 不影响签名 URL 有效(签名本来就是给私有对象访问用的);`private` 只废"无签名公开链接" |
