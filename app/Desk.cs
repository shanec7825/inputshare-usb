using System;
using System.IO;
using System.Text;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Threading;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
using System.Windows.Markup;
using System.Web.Script.Serialization;
using Forms = System.Windows.Forms;
using System.Runtime.InteropServices;

namespace InputShareDesk {
 internal class Desk {
  static string root=AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar);
  static JavaScriptSerializer json=new JavaScriptSerializer();
  static Window win; static Process bridge; static Forms.NotifyIcon tray;static bool locked, preview, closing, initialized,receiving,proofMode;
  static Mutex guard; static DispatcherTimer save; static string[] argv;
  static T Get<T>(string n) where T:FrameworkElement {return (T)win.FindName(n);}
  static Dictionary<string,object> Last=new Dictionary<string,object>();
  static string S(IDictionary<string,object> state,string key,string fallback=""){return state.ContainsKey(key)?Convert.ToString(state[key]):fallback;}
  static bool B(IDictionary<string,object> state,string key){return state.ContainsKey(key)&&state[key] is bool&&(bool)state[key];}
  static int N(IDictionary<string,object> state,string key,int fallback){int i;return Int32.TryParse(S(state,key),out i)?i:fallback;}
  static void T(string name,string value){Get<TextBlock>(name).Text=value;}
  static void Tag(string name,string value,bool active){var t=Get<TextBlock>(name);t.Text=value;t.Foreground=(Brush)new BrushConverter().ConvertFromString(active?"#146144":"#51655A");}
  static string Choice(string key, params string[] words){for(int i=0;i+1<words.Length;i+=2)if(key==words[i])return words[i+1];return key;}
  static void Cmd(object value){if(bridge!=null)try{bridge.StandardInput.WriteLine(json.Serialize(value));bridge.StandardInput.Flush();}catch(IOException){T("Notice","本地服务已关闭。");}catch(InvalidOperationException){}}
  static void Apply(Dictionary<string,object> s) {
   Last=s;locked=true;
   try{
    string usb=S(s,"usb","none"), ms=S(s,"mouse","off"),au=S(s,"audio","off"),fs=S(s,"files");
    bool ready=usb=="ready",busy=B(s,"busy");
    string dev=Choice(usb,"preview","界面预览 · 不接管设备","none","等待 USB","several","连接了多台设备","allow","等待平板授权","offline","USB 离线","other","非目标 USB 设备","ready","USB 已连接","broken","服务未启动");
    T("Device",dev);Get<System.Windows.Shapes.Ellipse>("DeviceDot").Fill=(Brush)new BrushConverter().ConvertFromString(ready?"#158857":"#74837B");
    Tag("MouseState",ready&&!B(s,"hasMouse")?"未配置适配器":Choice(ms,"off","已停止","ready","控制已连接","starting","正在握手","stopping","正在停止","lost","正在重连","failed","启动失败"),ms=="ready");
    Get<Button>("Mouse").Content=B(s,"wanted")||ms=="ready"?"暂停鼠标":"启动鼠标";Get<Button>("Mouse").IsEnabled=ready&&B(s,"hasMouse")||B(s,"wanted");
    Get<Slider>("Speed").Value=N(s,"pointer",100);Get<Slider>("Edge").Value=N(s,"edge",100);
    T("SpeedValue",Get<Slider>("Speed").Value.ToString("0")+"%");T("EdgeValue",Get<Slider>("Edge").Value.ToString("0")+"%");
    Get<CheckBox>("Pan").IsChecked=B(s,"pan"); string cm=S(s,"clipboard","both");
    Get<RadioButton>(cm=="off"?"ClipOff":cm=="receive"?"ClipReceive":"ClipBoth").IsChecked=true;
    Tag("ClipState",cm=="off"?"文字关闭":ms=="ready"?"文字通道就绪":"等待鼠标通道",cm!="off"&&ms=="ready");
    T("ImageState",!ready?"图片夹页 · 未连接":B(s,"imageOpen")?"图片夹页已打开":B(s,"images")?"图片夹页可打开":"未配置图片适配器");
    Get<Button>("Images").IsEnabled=ready&&B(s,"images");
    Tag("FileState",busy?"传输中":fs=="完成"?"已校验":fs=="已取消"?"已取消":(!String.IsNullOrEmpty(fs)?"未完成":ready?(B(s,"hasFile")?"可传输":"缺少 ADB"):"未连接"),busy||fs=="完成"||ready&&B(s,"hasFile")&&fs=="");
    T("TransferText",String.IsNullOrEmpty(fs)?"只传你选择的文件。":fs);Get<ProgressBar>("Bytes").Value=N(s,"pct",0);
    Get<Button>("Send").IsEnabled=Get<Button>("Receive").IsEnabled=ready&&B(s,"hasFile")&&!busy&&!receiving;
    Get<Button>("CancelFile").Visibility=busy?Visibility.Visible:Visibility.Collapsed;
    Tag("AudioState",Choice(au,"off","已关闭","no-usb","未连接","missing","缺少组件","waiting","等待连接","starting","正在启动","running","正在转发","failed","已中断"),au=="running");
    bool playing=au=="running"||au=="starting"||au=="waiting";
    Get<Button>("Audio").Content=playing?"关闭声音转发":"开启声音转发";
    Get<Button>("Audio").IsEnabled=playing||ready&&B(s,"hasAudio");
    T("AudioDetail",au=="running"?"转发进程在线 · 音量仍由电脑控制。":ready&&!B(s,"hasAudio")?"未配置 scrcpy 音频组件。":"耳机连电脑即可，无需重新配对。");
    T("Notice",S(s,"notice").Length>0?S(s,"notice"):"鼠标从左边缘切入 · Ctrl + Alt + S 返回电脑");
   } finally{locked=false;}
  }
  static void Save() {
   save.Stop();var d=new Dictionary<string,object>{{"pointer",(int)Get<Slider>("Speed").Value},{"edge",(int)Get<Slider>("Edge").Value},{"clipboard",Get<RadioButton>("ClipOff").IsChecked==true?"off":Get<RadioButton>("ClipReceive").IsChecked==true?"receive":"both"},{"pan",Get<CheckBox>("Pan").IsChecked==true}};
   if(preview||proofMode){T("Notice","预览设置 · 未写入电脑");return;}
   Cmd(new {op="prefs",value=d});
  }
  static void Change(){if(locked||!initialized)return;T("SpeedValue",Get<Slider>("Speed").Value.ToString("0")+"%");T("EdgeValue",Get<Slider>("Edge").Value.ToString("0")+"%");save.Stop();save.Start();}
  static void Restore(){if(!win.IsVisible)win.Show();if(win.WindowState==WindowState.Minimized)win.WindowState=WindowState.Normal;win.Activate();}
  static void Exit(){closing=true;if(tray!=null){tray.Visible=false;tray.Dispose();}Cmd(new {op="exit"});try{if(bridge!=null)bridge.StandardInput.Close();}catch{}Application.Current.Shutdown();}
  static Dictionary<string,object> Blank(string state){return new Dictionary<string,object>{{"kind","state"},{"usb",state},{"pan",true},{"pointer",100},{"edge",100},{"clipboard","both"}};}
  static void Load(){
   using (var file=File.OpenRead(Path.Combine(root,"app","Desk.xaml")))win=(Window)XamlReader.Load(file);
   win.MaxHeight=SystemParameters.WorkArea.Height;win.MaxWidth=SystemParameters.WorkArea.Width;
   win.Width=Math.Min(win.Width,win.MaxWidth);win.Height=Math.Min(win.Height,win.MaxHeight);
   save=new DispatcherTimer{Interval=TimeSpan.FromMilliseconds(350)};save.Tick+=(s,e)=>Save();
   Get<Slider>("Speed").ValueChanged+=(s,e)=>Change();Get<Slider>("Edge").ValueChanged+=(s,e)=>Change();
   Get<CheckBox>("Pan").Click+=(s,e)=>Change();
   foreach(string n in new[]{"ClipOff","ClipReceive","ClipBoth"})Get<RadioButton>(n).Checked+=(s,e)=>Change();
   Get<Button>("Mouse").Click+=(s,e)=>Cmd(new{op="mouse"});Get<Button>("Audio").Click+=(s,e)=>Cmd(new{op="audio"});
   Get<Button>("Images").Click+=(s,e)=>Cmd(new{op="images"});
   Get<Button>("CancelFile").Click+=(s,e)=>Cmd(new{op="cancel"});
   Get<Button>("Send").Click+=(s,e)=>{var f=new Microsoft.Win32.OpenFileDialog{Title="选择发到平板的文件"};if(f.ShowDialog(win)==true)Cmd(new{op="push",path=f.FileName});};
   Get<Button>("Receive").Click+=(s,e)=>{receiving=true;Get<Button>("Receive").IsEnabled=false;T("TransferText","正在载入平板 Download 文件列表…");Cmd(new{op="list"});};
   Get<Button>("Tray").Click+=(s,e)=>{if(preview){win.WindowState=WindowState.Minimized;return;}win.Hide();};
   win.Closing+=(s,e)=>{if(!closing){e.Cancel=true;if(preview||proofMode)Exit();else win.Hide();}};
   win.KeyDown+=(s,e)=>{if(e.Key==Key.Escape){if(preview)Exit();else win.Hide();}};
   Apply(Blank(preview?"preview":"none"));initialized=true;
  }
  static void SelectRemote(Dictionary<string,object> data){
   receiving=false;Get<Button>("Receive").IsEnabled=Get<Button>("Send").IsEnabled;
   var a=data.ContainsKey("items")?data["items"] as System.Collections.IEnumerable:null;
   List<string> opts=new List<string>();if(a!=null)foreach(var it in a)opts.Add(Convert.ToString(it));
   if(!B(data,"ok")||opts.Count==0){T("TransferText",B(data,"ok")?"Download 中没有可选文件。":"未能读取平板 Download。");return;}
   var w=new Window{Title="选择平板文件",Owner=win,Width=480,Height=330,WindowStartupLocation=WindowStartupLocation.CenterOwner,FontFamily=win.FontFamily};
   var stack=new DockPanel{Margin=new Thickness(15)};var confirm=new Button{Content="接到电脑",IsDefault=true,Height=34};
   DockPanel.SetDock(confirm,Dock.Bottom);stack.Children.Add(confirm);var ls=new ListBox{ItemsSource=opts,SelectedIndex=0};stack.Children.Add(ls);w.Content=stack;
   confirm.Click+=(o,e)=>{if(ls.SelectedItem!=null)w.DialogResult=true;};
   ls.MouseDoubleClick+=(o,e)=>{if(ls.SelectedItem!=null)w.DialogResult=true;};
   if(w.ShowDialog()!=true)return;
   string remote=Convert.ToString(ls.SelectedItem);var f=new Microsoft.Win32.SaveFileDialog{Title="另存到电脑（不会覆盖同名文件）",FileName=Path.GetFileName(remote)};
   if(f.ShowDialog(win)==true)Cmd(new{op="pull",remote=remote,path=f.FileName});
  }
  static void RunBackend(){
   try{
    var cpath=Path.Combine(root,"workstation.local.json");Dictionary<string,object> c=File.Exists(cpath)?json.Deserialize<Dictionary<string,object>>(File.ReadAllText(cpath)):new Dictionary<string,object>();
    string python=S(c,"python");if(String.IsNullOrEmpty(python))python="python.exe";
    var info=new ProcessStartInfo(python,"-I -B -X utf8 -u \""+Path.Combine(root,"backend","bridge.py")+"\""){CreateNoWindow=true,UseShellExecute=false,RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true,WorkingDirectory=root};
    bridge=new Process{StartInfo=info,EnableRaisingEvents=true};
    bridge.OutputDataReceived+=(o,e)=>{if(e.Data==null||e.Data.Length>1000000)return;try{var d=json.Deserialize<Dictionary<string,object>>(e.Data);win.Dispatcher.BeginInvoke(new Action(()=>{if(closing)return;if(S(d,"kind")=="state")Apply(d);else if(S(d,"kind")=="list")SelectRemote(d);}));}catch{}};
    bridge.ErrorDataReceived+=(o,e)=>{};
    bridge.Exited+=(o,e)=>{win.Dispatcher.BeginInvoke(new Action(()=>{if(closing)return;var x=Blank("broken");x["notice"]="本地控制器已退出，请检查 Python 和依赖配置。";Apply(x);}));};
    bridge.Start();bridge.BeginOutputReadLine();bridge.BeginErrorReadLine();
   }catch(Exception){var x=Blank("broken");x["notice"]="本地控制器未启动，请配置 Python。";Apply(x);}
  }
  static void Proof(string output){
   Directory.CreateDirectory(output);int checks=0;
   foreach(double scale in new[]{1.0,1.25,1.5}) foreach(bool compact in new[]{false,true}){
    var view=(FrameworkElement)win.Content;var size=compact?new Size(650,410):new Size(806,472);
    view.Measure(size);view.Arrange(new Rect(size));view.UpdateLayout();
    foreach(string key in new[]{"Speed","Edge","Pan","Mouse","ClipOff","ClipReceive","ClipBoth","Images","Send","Receive","Audio","Tray","Device"}){
     var el=Get<FrameworkElement>(key);var p=el.TransformToAncestor(view).Transform(new Point());if(el.ActualHeight<14||p.X<0||p.Y<0||p.X+el.ActualWidth>size.Width+1||p.Y+el.ActualHeight>size.Height+1)throw new InvalidDataException("Control clipped: "+key);checks++;
    }
    var bitmap=new RenderTargetBitmap((int)Math.Ceiling(size.Width*scale),(int)Math.Ceiling(size.Height*scale),96*scale,96*scale,PixelFormats.Pbgra32);bitmap.Render(view);
    var encoder=new PngBitmapEncoder();encoder.Frames.Add(BitmapFrame.Create(bitmap));using(var stream=File.Create(Path.Combine(output,(compact?"compact-":"desk-")+(int)(scale*100)+".png")))encoder.Save(stream);
   }
   var s=Blank("preview");s["pointer"]=142;s["edge"]=97;s["clipboard"]="receive";s["pan"]=false;Apply(s);
   if(Get<Slider>("Speed").Value!=142||Get<Slider>("Edge").Value!=97||Get<RadioButton>("ClipReceive").IsChecked!=true||Get<CheckBox>("Pan").IsChecked!=false)throw new InvalidDataException("settings binding");
   var t=Blank("ready");t["hasMouse"]=true;t["mouse"]="ready";t["audio"]="running";t["pct"]=48;t["busy"]=true;t["files"]="1.2 MB / 2.5 MB";t["images"]=true;t["hasFile"]=true;Apply(t);
   if(Get<ProgressBar>("Bytes").Value!=48||Get<TextBlock>("MouseState").Text!="控制已连接"||Get<TextBlock>("AudioState").Text!="正在转发"||Get<TextBlock>("FileState").Text!="传输中")throw new InvalidDataException("states binding");
   File.WriteAllText(Path.Combine(output,"proof.txt"),checks+" control bounds OK across 2 viewport sizes and 3 render densities; preferences and service-state bindings OK; no device accessed.");
  }
  [STAThread] static int Main(string[] args){argv=args;try{
    preview=args.Contains("--preview");int pi=Array.IndexOf(args,"--proof");proofMode=pi>=0;if(proofMode)preview=true;
    if(!preview){
      bool first;guard=new Mutex(true,"Local\\InputShare.OnePanel.Windows.1",out first);
      if(!first){var p=FindWindow(null,"InputShare Desk");if(p!=IntPtr.Zero){ShowWindow(p,9);SetForegroundWindow(p);}else MessageBox.Show("已有 InputShare 在运行。退出旧版后再开新版即可。","InputShare");return 0;}
    }
    var app=new Application{ShutdownMode=ShutdownMode.OnExplicitShutdown};Load();
    if(proofMode){Proof(args[pi+1]);return 0;}
    if(!preview){tray=new Forms.NotifyIcon{Text="InputShare Desk",Icon=System.Drawing.SystemIcons.Application,Visible=true};
      tray.DoubleClick+=(o,e)=>Restore();var menu=new Forms.ContextMenuStrip();menu.Items.Add("打开 InputShare",null,(o,e)=>Restore());menu.Items.Add("退出",null,(o,e)=>Exit());tray.ContextMenuStrip=menu;RunBackend();}
    else win.Title="InputShare Desk · 界面预览";
    if(args.Contains("--smoke-window")) {win.ContentRendered+=(o,e)=>win.Dispatcher.BeginInvoke(new Action(Exit),DispatcherPriority.ApplicationIdle);} win.Show();app.Run();return 0;
   }catch(Exception ex){if(proofMode&&argv!=null){int p=Array.IndexOf(argv,"--proof");if(p>=0&&p+1<argv.Length)File.WriteAllText(Path.Combine(argv[p+1],"error.txt"),ex.ToString());}
    else MessageBox.Show(ex.Message,"InputShare");return 1;}finally{if(guard!=null)guard.Dispose();}}
  [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern IntPtr FindWindow(string cls,string title);
  [DllImport("user32.dll")]static extern bool ShowWindow(IntPtr h,int n);
  [DllImport("user32.dll")]static extern bool SetForegroundWindow(IntPtr h);
 }
}