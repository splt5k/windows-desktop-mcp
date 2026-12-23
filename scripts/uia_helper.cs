using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Automation;

// Compativel com C# 5 (.NET Framework 4.x csc.exe)
class UiaHelper
{
    static readonly HashSet<string> InteractiveTypes = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
    {
        "Button", "Edit", "ComboBox", "CheckBox", "RadioButton", "MenuItem",
        "TabItem", "ListItem", "TreeItem", "Hyperlink", "Slider", "Document",
        "SplitButton", "DataItem"
    };

    // Sem isto o Windows devolve coordenadas escaladas em telas com 125%/150%.
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern bool SetProcessDPIAware();

    static int Main(string[] args)
    {
        SetProcessDPIAware();
        Console.OutputEncoding = Encoding.UTF8;
        long hwndVal = 0;
        int maxDepth = 6;
        int maxItems = 80;
        bool interactiveOnly = false;
        string filter = "";

        for (int i = 0; i < args.Length; i++)
        {
            string a = args[i];
            if (a == "--hwnd" && i + 1 < args.Length) { long.TryParse(args[++i], out hwndVal); }
            else if (a == "--max-depth" && i + 1 < args.Length) { int.TryParse(args[++i], out maxDepth); }
            else if (a == "--max-items" && i + 1 < args.Length) { int.TryParse(args[++i], out maxItems); }
            else if (a == "--interactive") { interactiveOnly = true; }
            else if (a == "--filter" && i + 1 < args.Length) { filter = args[++i] ?? ""; }
        }

        if (hwndVal == 0)
        {
            Console.Error.WriteLine("missing --hwnd");
            return 2;
        }
        if (maxDepth < 1) maxDepth = 1;
        if (maxItems < 1) maxItems = 1;
        string filterLow = filter.Trim().ToLowerInvariant();

        var items = new List<Dictionary<string, object>>();
        var sw = Stopwatch.StartNew();
        int deadlineMs = 2500;
        bool truncated = false;

        try
        {
            AutomationElement root = AutomationElement.FromHandle(new IntPtr(hwndVal));
            if (root != null)
            {
                Walk(root, 0, maxDepth, maxItems, interactiveOnly, filterLow, sw, deadlineMs, items, ref truncated);
            }
        }
        catch (Exception ex)
        {
            var errObj = new Dictionary<string, object>();
            errObj["hwnd"] = hwndVal;
            errObj["count"] = items.Count;
            errObj["truncated"] = true;
            errObj["error"] = ex.Message;
            errObj["items"] = items;
            Console.WriteLine(new JavaScriptSerializer().Serialize(errObj));
            return 1;
        }

        var result = new Dictionary<string, object>();
        result["hwnd"] = hwndVal;
        result["count"] = items.Count;
        result["truncated"] = truncated;
        result["elapsed_ms"] = sw.ElapsedMilliseconds;
        result["items"] = items;
        Console.WriteLine(new JavaScriptSerializer().Serialize(result));
        return 0;
    }

    static void Walk(
        AutomationElement el,
        int depth,
        int maxDepth,
        int maxItems,
        bool interactiveOnly,
        string filterLow,
        Stopwatch sw,
        int deadlineMs,
        List<Dictionary<string, object>> items,
        ref bool truncated)
    {
        if (items.Count >= maxItems || sw.ElapsedMilliseconds > deadlineMs)
        {
            truncated = true;
            return;
        }

        if (depth > 0)
        {
            try
            {
                AutomationElement.AutomationElementInformation cur = el.Current;
                if (!cur.IsOffscreen)
                {
                    Rect r = cur.BoundingRectangle;
                    bool validRect = !r.IsEmpty && !double.IsInfinity(r.Width) && !double.IsInfinity(r.Height) && r.Width > 0 && r.Height > 0;
                    if (validRect)
                    {
                        string progName = cur.ControlType != null ? cur.ControlType.ProgrammaticName : "";
                        if (progName.StartsWith("ControlType.")) progName = progName.Substring(12);
                        string name = cur.Name ?? "";
                        string autoId = cur.AutomationId ?? "";

                        bool typeOk = !interactiveOnly || InteractiveTypes.Contains(progName);
                        bool fltOk = filterLow.Length == 0 ||
                                     name.ToLowerInvariant().Contains(filterLow) ||
                                     progName.ToLowerInvariant().Contains(filterLow) ||
                                     autoId.ToLowerInvariant().Contains(filterLow);

                        if (typeOk && fltOk && (name.Length > 0 || autoId.Length > 0 || interactiveOnly))
                        {
                            string val = "";
                            object patObj;
                            if (el.TryGetCurrentPattern(ValuePattern.Pattern, out patObj))
                            {
                                try
                                {
                                    string rawVal = ((ValuePattern)patObj).Current.Value;
                                    if (!string.IsNullOrEmpty(rawVal))
                                    {
                                        val = rawVal.Length > 120 ? rawVal.Substring(0, 120) : rawVal;
                                    }
                                }
                                catch { }
                            }

                            int x = (int)Math.Round(r.Left);
                            int y = (int)Math.Round(r.Top);
                            int w = (int)Math.Round(r.Width);
                            int h = (int)Math.Round(r.Height);

                            var item = new Dictionary<string, object>();
                            item["name"] = name.Length > 120 ? name.Substring(0, 120) : name;
                            item["type"] = progName;
                            item["auto_id"] = autoId;
                            item["value"] = val;
                            item["rect"] = new int[] { x, y, w, h };
                            item["center"] = new int[] { x + (w / 2), y + (h / 2) };
                            items.Add(item);

                            if (items.Count >= maxItems)
                            {
                                truncated = true;
                                return;
                            }
                        }
                    }
                }
            }
            catch (ElementNotAvailableException)
            {
                return;
            }
            catch (InvalidOperationException)
            {
                return;
            }
        }

        if (depth >= maxDepth) return;

        AutomationElement child = null;
        try
        {
            child = TreeWalker.ControlViewWalker.GetFirstChild(el);
        }
        catch
        {
            return;
        }

        while (child != null)
        {
            if (items.Count >= maxItems || sw.ElapsedMilliseconds > deadlineMs)
            {
                truncated = true;
                return;
            }
            Walk(child, depth + 1, maxDepth, maxItems, interactiveOnly, filterLow, sw, deadlineMs, items, ref truncated);
            try
            {
                child = TreeWalker.ControlViewWalker.GetNextSibling(child);
            }
            catch
            {
                break;
            }
        }
    }
}
