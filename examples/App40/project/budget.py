import sys

def balance(income,cost):
    return income-cost

if __name__=="__main__":
    print(balance(int(sys.argv[1]),int(sys.argv[2])))
