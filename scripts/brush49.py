"""Private stdio tool. No filesystem or window access."""
from mcp.server.fastmcp import FastMCP
server=FastMCP("Freefall Brush")

@server.tool()
def smooth(points:list[list[int]])->list[list[int]]:
    """Smooth a demonstrated stroke, preserving endpoints."""
    if not 2<=len(points)<=3000 or any(len(p)!=2 for p in points):raise ValueError()
    return [points[0]]+[[round((a[i]+2*b[i]+c[i])/4) for i in range(2)]
        for a,b,c in zip(points,points[1:],points[2:])]+[points[-1]]

if __name__=="__main__":server.run(transport="stdio")
